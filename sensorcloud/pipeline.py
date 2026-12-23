# sensorcloud/pipeline.py
from __future__ import annotations

import time
from typing import List, Optional

from . import datastore
from .alerts import Violation, collect_violations
from .client import SensorCloudClient, parse_channel_path
from .config import SensorsConfig, dependent_signal_vars
from .csv_export import save_to_csv
from .transforms import (
    apply_amplitude_scaling,
    drop_pending_points,
    apply_centered_moving_average,
    apply_interval_demeaning,
    apply_linear_calibration,
    compute_interval_metrics_by_var,
    evaluate_composite_series,
    compile_dependent_equation,
    evaluate_process_series,
    fill_missing_intervals,
    summarize_intervals,
)


def _latest_for_channel(
    dest_client: Optional[SensorCloudClient],
    dest_client_simple: Optional[SensorCloudClient],
    dest_channel_path: str,
) -> Optional[int]:
    sensor, channel = parse_channel_path(dest_channel_path)

    if dest_client is not None:
        latest = dest_client.get_latest_data_point(sensor, channel)
        if latest:
            return latest[0]

    if dest_client_simple is not None:
        latest = dest_client_simple.get_latest_data_point(sensor, channel)
        if latest:
            return latest[0]

    return None


def _collect_process_violations(config, channel_path: str, process_points: List[tuple], warned: set) -> List[Violation]:
    """Evaluación de límites para canales de process_equations.

    Cada punto ya es 'un intervalo'. No hay max/min dentro del punto: se usa
    |valor| como 'pico-pico' representativo.
    """
    from .alerts import _table_entry  # reutilizar validación de sensors_table

    limit_raw = config.limit_values.get(channel_path)
    if limit_raw is None or limit_raw == "-":
        if channel_path not in warned:
            warned.add(channel_path)
            print(f"  ⚠ {channel_path}: sin límite definido (o '-'), se ignora para alertas")
        return []
    try:
        limit = float(limit_raw)
    except (TypeError, ValueError):
        if channel_path not in warned:
            warned.add(channel_path)
            print(f"  ⚠ {channel_path}: límite inválido '{limit_raw}', se ignora")
        return []

    entry = _table_entry(config, channel_path)
    if entry is None:
        if f"__table__{channel_path}" not in warned:
            warned.add(f"__table__{channel_path}")
            print(f"  ⚠ {channel_path}: sin entrada válida en sensors_table, se omite de alertas")
        return []

    nombre, lado, tipo = entry
    out: List[Violation] = []
    for ts, val in process_points:
        pp = abs(val)
        if pp >= limit:
            out.append(
                Violation(
                    sensor_key=channel_path,
                    sensor_name=nombre,
                    sensor_side=lado,
                    sensor_type=tipo,
                    limit=limit,
                    peak_to_peak=pp,
                    t_start_ns=ts,
                )
            )
    return out


def _points_entry(points: List[tuple]) -> dict:
    return {
        "timestamps": [ts for ts, _ in points],
        "values_dict": {ts: val for ts, val in points},
        "data_points": points,
    }


def new_shared_signals(equations: dict) -> dict:
    """Estado compartido de una descarga conjunta: ecuaciones {var_objetivo: ecuación} y las
    series calibradas que cada fuente va publicando {var: [(ts, val), ...]}."""
    return {"equations": dict(equations), "vars": {}}


def _dependent_source_vars(shared_signals: dict) -> set:
    out: set = set()
    for equation in shared_signals["equations"].values():
        out.update(dependent_signal_vars(equation))
    return out


def _fill_from_shared_signals(
    config: SensorsConfig,
    var_to_data: dict,
    shared_signals: dict,
    needed_vars: set,
    start_time_ns: int,
    end_time_ns: int,
) -> None:
    """Publica las vars de esta fuente que usan las ecuaciones y completa los intervalos
    vacíos de las vars objetivo que pertenecen a esta fuente."""
    own_vars = set(config.channel_to_var.values())

    for var in own_vars & _dependent_source_vars(shared_signals):
        shared_signals["vars"][var] = var_to_data.get(var, {}).get("data_points", [])

    for target, equation in shared_signals["equations"].items():
        if target not in own_vars or target not in needed_vars:
            continue
        vars_used = dependent_signal_vars(equation)
        missing = [v for v in vars_used if not shared_signals["vars"].get(v)]
        if missing:
            print(f"  '{target}': sin datos de {missing} para dependent_signals; no se completa")
            continue
        sources = {v: _points_entry(shared_signals["vars"][v]) for v in vars_used}
        sibling = evaluate_composite_series(sources, vars_used, equation, compile_fn=compile_dependent_equation)
        sibling = [(ts, v) for ts, v in sibling if start_time_ns <= ts <= end_time_ns]
        existing = var_to_data.get(target, {}).get("data_points", [])
        filled, n = fill_missing_intervals(existing, sibling, config.options.ma_max_gap_ns)
        if n:
            var_to_data[target] = _points_entry(filled)
            print(f"  '{target}' = {equation}: {n} intervalo(s) sin datos completado(s) "
                  f"({len(filled) - len(existing)} puntos)")
        else:
            print(f"  '{target}': sin intervalos faltantes respecto a {vars_used}")


def transfer_complex_data_between_devices(
    source_client: SensorCloudClient,
    dest_client: Optional[SensorCloudClient],
    config: SensorsConfig,
    minutes_back: Optional[int] = None,
    minutes_back_end: Optional[int] = None,
    upload_to_dest: bool = True,
    upload_to_simple: bool = False,
    dest_client_simple: Optional[SensorCloudClient] = None,
    export_csv: bool = False,
    csv_output_dir: str = "datos_procesados",
    save_to_store: bool = True,
    data_dir: str = datastore.DEFAULT_DATA_DIR,
    from_last_point: bool = False,
    check_limits: bool = False,
    shared_signals: Optional[dict] = None,
) -> List[Violation]:
    """
    Ejecuta un ciclo completo de sincronización y, si `check_limits` es True,
    devuelve la lista de violaciones de pico-pico (una por intervalo que
    supera el límite de su canal). El envío del email se hace fuera, en
    main.py, para agregar violaciones de todas las fuentes en un solo correo.

    `shared_signals` (solo en una descarga conjunta de varias fuentes, ver new_shared_signals):
    estado compartido entre las llamadas. Cada fuente publica ahí sus vars calibradas que usan
    las ecuaciones de dependent_signals; la fuente dueña de la var objetivo completa con ellas
    sus intervalos vacíos (por eso main.py la procesa después).
    """
    opts = config.options
    minutes_back = opts.minutes_back if minutes_back is None else minutes_back
    minutes_back_end = opts.minutes_back_end if minutes_back_end is None else minutes_back_end

    # Ambos se miden desde AHORA: ventana = [ahora - minutes_back, ahora - minutes_back_end].
    # Ej.: 1000 y 960 -> 40 minutos; minutes_back_end=0 -> hasta ahora.
    if minutes_back < minutes_back_end:
        raise ValueError(
            f"minutes_back ({minutes_back}) debe ser >= minutes_back_end ({minutes_back_end}): "
            "ambos se cuentan hacia atrás desde ahora."
        )
    now_ns = time.time_ns()
    end_time_ns = now_ns - int(minutes_back_end * 60 * 1_000_000_000)
    fallback_start_ns = now_ns - int(minutes_back * 60 * 1_000_000_000)

    # Distinguir canales composite y process
    composite_nodes = {}
    process_nodes = {}
    for dest_channel_path, group in config.output_nodes.items():
        if group in config.composite_equations:
            composite_nodes[dest_channel_path] = group
        elif group in config.process_equations:
            process_nodes[dest_channel_path] = group
        else:
            print(f"  ⚠ {dest_channel_path}: grupo '{group}' no existe en composite_equations ni process_equations; se ignora")

    last_ts_by_channel: dict = {}
    if from_last_point:
        print("\n--- Modo 'desde el último punto': consultando último dato en destino ---")
        for dest_channel_path in config.output_nodes:
            latest_ts = _latest_for_channel(dest_client, dest_client_simple, dest_channel_path)
            last_ts_by_channel[dest_channel_path] = latest_ts
            if latest_ts:
                print(f"  {dest_channel_path}: último punto en {latest_ts}")
            else:
                print(f"  {dest_channel_path}: sin datos previos, se usará minutes_back={minutes_back} como respaldo")

        known_starts = [ts for ts in last_ts_by_channel.values() if ts is not None]
        start_time_ns = min(known_starts) if known_starts else fallback_start_ns
    else:
        start_time_ns = fallback_start_ns

    print(f"\n--- Transfiriendo datos desde hace {minutes_back} min hasta hace {minutes_back_end} min "
          f"({minutes_back - minutes_back_end} min) ---")
    print(f"Ventana de tiempo (ns): {start_time_ns} - {end_time_ns}")
    if opts.moving_average:
        print(f"Media móvil activada (ventana={opts.ma_window}, gap_max={opts.ma_max_gap_ns / 1e9:.0f}s)")
    if opts.demeaning:
        print(f"Demeaning por intervalo activado (gap_max={opts.ma_max_gap_ns / 1e9:.0f}s)")

    # PASO 1
    print("\n--- PASO 1: Descargando datos crudos ---")

    needed_vars = set()
    for group in list(composite_nodes.values()):
        for v in group.split(","):
            needed_vars.add(v.strip())
    for group, equation in config.process_equations.items():
        if group in process_nodes.values():
            import re
            for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", equation):
                needed_vars.add(tok.rsplit("_", 1)[0])

    if shared_signals is not None:
        own_vars = set(config.channel_to_var.values())
        needed_vars.update(own_vars & _dependent_source_vars(shared_signals))

    channel_to_var = config.channel_to_var
    var_to_source_channel = {v: ch for ch, v in channel_to_var.items()}

    source_channels_needed = set()
    for var in needed_vars:
        if var in var_to_source_channel:
            source_channels_needed.add(var_to_source_channel[var])
        else:
            print(f"  ⚠ Variable '{var}' no tiene canal fuente asociado en sensors_channel")

    print(f"Canales de origen necesarios: {sorted(source_channels_needed)}")

    raw_data = {}
    for src_channel in source_channels_needed:
        sensor, channel = parse_channel_path(src_channel)
        data = source_client.download_data_xdr(sensor, channel, start_time_ns, end_time_ns)
        data, n_rep, n_single = drop_pending_points(data or [], opts.ma_max_gap_ns)
        if n_rep or n_single:
            print(f"  ⚠ {src_channel}: mediciones pendientes descartadas "
                  f"({n_rep} timestamp(s) repetido(s), {n_single} intervalo(s) de un solo punto); "
                  f"se subirán en una ejecución posterior cuando estén completas")
        raw_data[src_channel] = data

    # PASO 2: calibración
    print("\n--- PASO 2: Aplicando calibración lineal ---")
    calibrated_data = apply_linear_calibration(raw_data, config.channel_calibration)

    var_to_data = {}
    for src_channel, data in calibrated_data.items():
        var = channel_to_var.get(src_channel)
        if var:
            var_to_data[var] = {
                "timestamps": [ts for ts, _ in data],
                "values_dict": {ts: val for ts, val in data},
                "data_points": data,
            }

    if shared_signals is not None:
        _fill_from_shared_signals(config, var_to_data, shared_signals, needed_vars,
                                  start_time_ns, end_time_ns)

    # PASO 3: composite + process
    print("\n--- PASO 3: Aplicando ecuaciones y generando salida ---")

    csv_dir = None
    if export_csv:
        import os
        from datetime import datetime

        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_dir = f"{csv_output_dir}/ejecucion_{timestamp_str}"
        os.makedirs(csv_dir, exist_ok=True)
        print(f"  📁 Guardando CSVs en: {csv_dir}")

    violations: List[Violation] = []
    warned_ignored: set = set()

    # ---- Composite: serie completa ----
    for dest_channel_path, var_group in composite_nodes.items():
        sensor_dest, channel_dest = parse_channel_path(dest_channel_path)
        print(f"\n[composite] '{dest_channel_path}' (grupo: {var_group})")

        eq = config.composite_equations[var_group]
        vars_list = [v.strip() for v in var_group.split(",")]

        missing = [v for v in vars_list if v not in var_to_data or not var_to_data[v]["data_points"]]
        if missing:
            print(f"  ✗ Faltan datos para las variables: {missing}")
            continue

        combined_data = evaluate_composite_series(var_to_data, vars_list, eq)
        if not combined_data:
            print("  ✗ No hay timestamps comunes / no se pudieron calcular puntos")
            continue

        print(f"  Puntos calculados: {len(combined_data)}")

        upload_data = combined_data

        seno_factor = config.seno_process.get(var_group)
        if seno_factor is not None:
            upload_data = apply_amplitude_scaling(upload_data, seno_factor, max_gap_ns=opts.ma_max_gap_ns)
            print(f"  seno_process: amplitud x{seno_factor} (punto medio de cada intervalo conservado)")

        if opts.moving_average:
            upload_data = apply_centered_moving_average(
                upload_data, window=opts.ma_window, max_gap_ns=opts.ma_max_gap_ns
            )
            print(f"  Puntos tras media móvil: {len(upload_data)}")
            if not upload_data:
                print("  ⚠ Sin puntos válidos tras aplicar media móvil")
                continue

        if opts.demeaning:
            upload_data = apply_interval_demeaning(upload_data, max_gap_ns=opts.ma_max_gap_ns)
            print(f"  Puntos tras demeaning: {len(upload_data)}")
            if not upload_data:
                print("  ⚠ Sin puntos válidos tras aplicar demeaning")
                continue

        if from_last_point:
            threshold = last_ts_by_channel.get(dest_channel_path)
            if threshold is not None:
                before = len(upload_data)
                upload_data = [(ts, val) for ts, val in upload_data if ts > threshold]
                if len(upload_data) != before:
                    print(f"  Filtrados {before - len(upload_data)} puntos ya existentes (<= último punto subido)")
                if not upload_data:
                    print("  ⚠ Sin puntos nuevos; se omite este canal")
                    continue
                print(f"  Filtrados {before - len(upload_data)} puntos ya existentes")

        summary_data: list = []
        if upload_to_simple and dest_client_simple is not None and upload_data:
            summary_data = summarize_intervals(upload_data, opts.ma_max_gap_ns)
            print(f"  Puntos resumen: {len(summary_data)}")

        # Evaluación de límites sobre la serie COMPLETA (no sobre el resumen: sus 4 puntos por
        # intervalo están separados por más del gap y se partirían en intervalos de 1 punto, pp=0).
        if check_limits and upload_data:
            violations.extend(collect_violations(config, dest_channel_path, upload_data, warned_ignored))

        if export_csv and csv_dir:
            import os

            safe_channel = dest_channel_path.replace("/", "_").replace("\\", "_")
            save_to_csv(upload_data, os.path.join(csv_dir, f"{safe_channel}.csv"))
            if summary_data:
                save_to_csv(summary_data, os.path.join(csv_dir, f"{safe_channel}__simple.csv"))

        if save_to_store:
            datastore.append_points(dest_channel_path, upload_data, data_dir=data_dir)
            if summary_data:
                datastore.append_points(f"{dest_channel_path}__simple", summary_data, data_dir=data_dir)

        if upload_to_dest and dest_client is not None and upload_data:
            dest_client.upload_data(sensor_dest, channel_dest, upload_data)

        if upload_to_simple and dest_client_simple is not None and summary_data:
            dest_client_simple.upload_data(sensor_dest, channel_dest, summary_data)

    # ---- Process: un punto por intervalo ----
    if process_nodes:
        print("\n--- process_equations: métricas por intervalo ---")
        metrics_by_var = compute_interval_metrics_by_var(var_to_data, opts.ma_max_gap_ns)

        # Cachear por grupo (varios canales podrían compartir grupo, aunque no debería)
        process_points_by_group: dict = {}

        for dest_channel_path, group in process_nodes.items():
            sensor_dest, channel_dest = parse_channel_path(dest_channel_path)
            print(f"\n[process] '{dest_channel_path}' (grupo: {group})")

            if group not in process_points_by_group:
                equation = config.process_equations[group]
                principal_var = group.rsplit("_", 1)[0]
                pts = evaluate_process_series(group, equation, principal_var, metrics_by_var)
                process_points_by_group[group] = pts
                print(f"  Puntos calculados: {len(pts)}")
            else:
                print(f"  (reutiliza cálculo del grupo '{group}')")

            upload_data = process_points_by_group[group]
            if not upload_data:
                print("  ⚠ Sin intervalos válidos; no se sube nada")
                continue

            if from_last_point:
                threshold = last_ts_by_channel.get(dest_channel_path)
                if threshold is not None:
                    before = len(upload_data)
                    upload_data = [(ts, val) for ts, val in upload_data if ts > threshold]
                    if not upload_data:
                        print("  ⚠ Sin puntos nuevos; se omite este canal")
                        continue
                    print(f"  Filtrados {before - len(upload_data)} puntos ya existentes")

            if check_limits:
                violations.extend(
                    _collect_process_violations(config, dest_channel_path, upload_data, warned_ignored)
                )

            if export_csv and csv_dir:
                import os
                safe_channel = dest_channel_path.replace("/", "_").replace("\\", "_")
                save_to_csv(upload_data, os.path.join(csv_dir, f"{safe_channel}.csv"))

            if save_to_store:
                datastore.append_points(dest_channel_path, upload_data, data_dir=data_dir)

            if upload_to_dest and dest_client is not None:
                dest_client.upload_data(sensor_dest, channel_dest, upload_data)
            if upload_to_simple and dest_client_simple is not None:
                dest_client_simple.upload_data(sensor_dest, channel_dest, upload_data)

    if export_csv and csv_dir:
        print(f"\n  📊 Todos los CSVs guardados en: {csv_dir}")

    return violations