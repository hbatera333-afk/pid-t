from __future__ import annotations

from pathlib import Path
import math
from datetime import timedelta
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

try:
    from streamlit_plotly_events import plotly_events
    HAS_PLOTLY_EVENTS = True
except Exception:
    HAS_PLOTLY_EVENTS = False

from pid_core import PIDTuning, SimulationConfig, simulate_closed_loop
from robust_processing import (
    analyze_loop,
    OUTLIER_METHOD_LABELS,
    MODEL_LABELS,
    TUNING_METHOD_LABELS,
    controller_convention_text,
)
from reporting import build_report_docx


st.set_page_config(page_title="PID Tuner Pro v10", page_icon="🎛️", layout="wide")
st.title("🎛️ PID Tuner Pro v10 — versão de campo")
st.caption(
    "Diagnóstico robusto de malhas, pré-visualização do histórico, exclusão manual por janelas de tempo, "
    "múltiplos métodos de outlier, múltiplos modelos de processo e comparação clara das sintonias."
)

if "portfolio" not in st.session_state:
    st.session_state.portfolio = []
if "last_entry" not in st.session_state:
    st.session_state.last_entry = None
if "last_report_bytes" not in st.session_state:
    st.session_state.last_report_bytes = None
if "manual_tuning" not in st.session_state:
    st.session_state.manual_tuning = None
if "current_pid_tuning" not in st.session_state:
    st.session_state.current_pid_tuning = None
if "manual_exclusion_windows" not in st.session_state:
    st.session_state.manual_exclusion_windows = []
if "last_uploaded_name" not in st.session_state:
    st.session_state.last_uploaded_name = None
if "selection_candidate" not in st.session_state:
    st.session_state.selection_candidate = None

PRIMARY_COLORS = {
    "pv": "#1f5fbf",
    "sp": "#0f766e",
    "mv": "#c62828",
    "outlier": "#f59e0b",
}
COMPARE_PALETTE = ["#1d4ed8", "#06b6d4", "#16a34a", "#ef4444", "#8b5cf6", "#f59e0b", "#ec4899", "#475569"]

OUTLIER_METHOD_HELP = {
    "hampel": "Detecta picos locais comparando cada ponto com a mediana da sua vizinhança. Bom para spikes isolados.",
    "robust_z": "Compara o resíduo em relação à tendência local. Bom quando existe ruído mais espalhado ou caudas pesadas.",
    "iqr_diff": "Olha saltos anormais entre amostras consecutivas. Bom para degraus espúrios e glitches rápidos.",
    "rolling_iqr": "Usa bandas locais por quartis ao longo do tempo. Bom para sinais cuja amplitude muda ao longo da janela.",
    "global_mad": "Filtra extremos globais em torno da mediana. Bom para um primeiro passe conservador.",
}

MODEL_METRIC_HELP = {
    "RMSE": "Mede o erro médio quadrático entre PV real e PV prevista. Quanto menor, melhor.",
    "FIT": "Mostra quanto da forma do sinal real foi reproduzida pelo modelo. Quanto maior, melhor.",
    "R2": "Indica quanto da variabilidade da PV é explicada pelo modelo. Quanto mais próximo de 1, melhor.",
}

SIM_METRIC_HELP = {
    "TV(MV)": "Movimentação acumulada da saída de controle. Quanto maior, mais esforço de válvula/atuador.",
    "IAE": "Integral do erro absoluto. Penaliza erro persistente; menor costuma indicar sintonia mais eficiente.",
    "ISE": "Integral do erro ao quadrado. Penaliza fortemente erros grandes e picos transitórios.",
    "ITAE": "Integral do tempo vezes erro absoluto. Penaliza especialmente respostas demoradas.",
    "Overshoot": "Quanto a PV passa do alvo antes de estabilizar. Em processos críticos, excesso costuma ser indesejável.",
    "Settling": "Tempo para a PV entrar e permanecer próxima do alvo. Menor é melhor, desde que sem agressividade excessiva.",
}

# ---------- helper functions ----------
def _standardize_preview_df(raw_df, time_col, pv_col, sp_col, mv_col):
    selected = [time_col, pv_col] + ([sp_col] if sp_col else []) + ([mv_col] if mv_col else [])
    df = raw_df[selected].copy()
    rename = {time_col: "time", pv_col: "pv"}
    if sp_col:
        rename[sp_col] = "sp"
    if mv_col:
        rename[mv_col] = "mv"
    df = df.rename(columns=rename)
    parsed = pd.to_datetime(df["time"], errors="coerce", format="mixed")
    if parsed.notna().any():
        df["time"] = parsed
        is_datetime = True
    else:
        df["time"] = pd.to_numeric(df["time"], errors="coerce")
        is_datetime = False
    for col in ["pv", "sp", "mv"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["time", "pv"]).sort_values("time").reset_index(drop=True)
    return df, is_datetime


def _reset_upload_state(uploaded_name: str):
    if st.session_state.last_uploaded_name != uploaded_name:
        st.session_state.manual_exclusion_windows = []
        st.session_state.last_entry = None
        st.session_state.last_report_bytes = None
        st.session_state.manual_tuning = None
        st.session_state.last_uploaded_name = uploaded_name


def _serialize_bound(value):
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return float(value)


def _deserialize_bound(value, is_datetime: bool):
    if is_datetime:
        return pd.to_datetime(value)
    return float(value)


def _apply_manual_exclusions(raw_df, time_col, windows):
    if not windows:
        return raw_df.copy(), 0
    df = raw_df.copy()
    parsed = pd.to_datetime(df[time_col], errors="coerce", format="mixed")
    if parsed.notna().any():
        time_vals = parsed
        is_datetime = True
    else:
        time_vals = pd.to_numeric(df[time_col], errors="coerce")
        is_datetime = False
    mask = pd.Series(False, index=df.index)
    for w in windows:
        start = _deserialize_bound(w["start"], is_datetime)
        end = _deserialize_bound(w["end"], is_datetime)
        if is_datetime:
            mask |= (time_vals >= start) & (time_vals <= end)
        else:
            mask |= (time_vals >= float(start)) & (time_vals <= float(end))
    removed = int(mask.sum())
    return df.loc[~mask].copy(), removed


def _format_window_table(windows, is_datetime: bool):
    rows = []
    for i, w in enumerate(windows, start=1):
        start = _deserialize_bound(w["start"], is_datetime)
        end = _deserialize_bound(w["end"], is_datetime)
        rows.append({"#": i, "Início": start, "Fim": end})
    return pd.DataFrame(rows)


def _make_preload_figure(preview_df, exclusion_windows=None):
    exclusion_windows = exclusion_windows or []
    has_mv = "mv" in preview_df.columns
    fig = make_subplots(
        rows=2 if has_mv else 1,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.14,
        row_heights=[0.64, 0.36] if has_mv else [1.0],
    )
    fig.add_trace(go.Scatter(x=preview_df["time"], y=preview_df["pv"], name="PV", line=dict(width=1.8, color=PRIMARY_COLORS["pv"])), row=1, col=1)
    if "sp" in preview_df.columns:
        fig.add_trace(go.Scatter(x=preview_df["time"], y=preview_df["sp"], name="SP", line=dict(width=1.6, dash="dash", color=PRIMARY_COLORS["sp"])), row=1, col=1)
    if has_mv:
        fig.add_trace(go.Scatter(x=preview_df["time"], y=preview_df["mv"], name="OUT / MV", line=dict(width=1.5, color=PRIMARY_COLORS["mv"])), row=2, col=1)

    for w in exclusion_windows:
        fig.add_vrect(x0=w["start"], x1=w["end"], fillcolor="#ef4444", opacity=0.14, line_width=0)

    fig.update_layout(
        height=610 if has_mv else 440,
        title="Pré-visualização do histórico bruto",
        hovermode="x unified",
        legend_title="Variáveis",
        margin=dict(l=20, r=20, t=60, b=20),
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        dragmode="select",
    )
    fig.update_xaxes(title_text="Timestamp", showgrid=True, gridcolor="#e5e7eb", rangeslider_visible=not has_mv)
    fig.update_yaxes(title_text="PV", row=1, col=1, showgrid=True, gridcolor="#e5e7eb")
    if has_mv:
        fig.update_yaxes(title_text="MV / OUT", row=2, col=1, showgrid=True, gridcolor="#e5e7eb")
        fig.add_annotation(text="PV e SP", xref="paper", yref="paper", x=0.5, y=1.03, showarrow=False, font=dict(size=15, color="#334155"))
        fig.add_annotation(text="MV / OUT", xref="paper", yref="paper", x=0.5, y=0.39, showarrow=False, font=dict(size=15, color="#334155"))
    return fig


def _make_raw_clean_figure(entry):
    raw = entry.raw_data.copy()
    clean = entry.clean_data.copy()
    has_mv = "mv" in raw.columns
    fig = make_subplots(
        rows=2 if has_mv else 1,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.14,
        row_heights=[0.66, 0.34] if has_mv else [1.0],
    )
    fig.add_trace(go.Scatter(x=raw["time"], y=raw["pv"], name="PV bruta", opacity=0.30, line=dict(width=1, color="#94a3b8")), row=1, col=1)
    fig.add_trace(go.Scatter(x=clean["time"], y=clean["pv"], name="PV limpa", line=dict(width=2.1, color=PRIMARY_COLORS["pv"])), row=1, col=1)
    if "sp" in raw.columns:
        fig.add_trace(go.Scatter(x=raw["time"], y=raw["sp"], name="SP", line=dict(width=1.6, dash="dash", color=PRIMARY_COLORS["sp"])), row=1, col=1)
    if "outlier_flag" in raw.columns:
        mask = raw["outlier_flag"] == 1
        if mask.any():
            fig.add_trace(go.Scatter(x=raw.loc[mask, "time"], y=raw.loc[mask, "pv"], mode="markers", name="Pontos sinalizados", marker=dict(size=6, symbol="x", color=PRIMARY_COLORS["outlier"])), row=1, col=1)
    if has_mv:
        fig.add_trace(go.Scatter(x=clean["time"], y=clean["mv"], name="MV limpa", line=dict(width=1.7, color=PRIMARY_COLORS["mv"])), row=2, col=1)
    fig.update_layout(
        height=560 if has_mv else 430,
        title="Resultado da limpeza e exclusão de outliers",
        hovermode="x unified",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        margin=dict(l=20, r=20, t=60, b=20),
    )
    fig.update_xaxes(title_text="Tempo", showgrid=True, gridcolor="#e5e7eb")
    fig.update_yaxes(title_text="PV", row=1, col=1, showgrid=True, gridcolor="#e5e7eb")
    if has_mv:
        fig.update_yaxes(title_text="MV", row=2, col=1, showgrid=True, gridcolor="#e5e7eb")
        fig.add_annotation(text="PV bruta x PV limpa", xref="paper", yref="paper", x=0.5, y=1.03, showarrow=False, font=dict(size=15, color="#334155"))
        fig.add_annotation(text="MV limpa", xref="paper", yref="paper", x=0.5, y=0.39, showarrow=False, font=dict(size=15, color="#334155"))
    return fig


def _abs_sim_frame(entry, payload):
    sim = payload["simulation"]
    baseline_pv = float(payload.get("baseline_pv", entry.clean_data["pv"].median()))
    # Para a leitura visual, usamos o patamar atual da PV como referência do passo.
    baseline_sp = baseline_pv
    df = sim.data.copy()
    out = pd.DataFrame({
        "time_min": df["time"] / 60.0,
        "pv_abs": df["pv"] + baseline_pv,
        "sp_abs": df["sp"] + baseline_sp,
        "mv": df["mv"],
        "error": (df["sp"] + baseline_sp) - (df["pv"] + baseline_pv),
        "p_term": df.get("p_term", 0.0),
        "i_term": df.get("i_term", 0.0),
        "d_term": df.get("d_term", 0.0),
    })
    return out


def _score_explanation_df(entry):
    m = entry.performance_metrics
    rows = [
        {"Indicador": "RMSE SP-PV", "Valor": f"{m['rmse']:.4f}", "Leitura simples": "Quanto menor, mais próxima a PV ficou do alvo.", "Como isso impacta": "Erro alto derruba a nota e indica necessidade de ajuste."},
        {"Indicador": "Desvio padrão da PV", "Valor": f"{m['pv_std']:.4f}", "Leitura simples": "Mostra o quanto a variável oscila.", "Como isso impacta": "Oscilação alta costuma gerar instabilidade percebida pelo operador e pelo cliente."},
        {"Indicador": "Movimentação média da MV", "Valor": f"{m['mv_move_mean']:.4f}", "Leitura simples": "Mostra o esforço médio do atuador.", "Como isso impacta": "MV muito agitada acelera desgaste e pode indicar sintonia agressiva."},
        {"Indicador": "PV dentro de ±0,10", "Valor": f"{m['within_010_pct']:.1f}%", "Leitura simples": "Percentual do tempo em que a PV ficou perto do alvo.", "Como isso impacta": "Quanto maior, melhor a estabilidade percebida em planta."},
        {"Indicador": "PV dentro de ±0,05", "Valor": f"{m['within_005_pct']:.1f}%", "Leitura simples": "Faixa mais exigente de qualidade da regulação.", "Como isso impacta": "Bom indicador de qualidade fina da malha."},
        {"Indicador": "Saturação da MV", "Valor": f"{0 if pd.isna(m['sat_frac_pct']) else m['sat_frac_pct']:.2f}%", "Leitura simples": "Percentual do tempo junto aos limites do atuador.", "Como isso impacta": "Saturação frequente limita a capacidade de controle."},
    ]
    return pd.DataFrame(rows)


def _metric_card(label, value, explanation, color="#0f172a"):
    st.markdown(f"""<div style='padding:0.85rem 1rem;border:1px solid #e5e7eb;border-radius:12px;background:#fff;'>
        <div style='font-size:0.86rem;color:#475569;margin-bottom:0.35rem'>{label}</div>
        <div style='font-size:2rem;font-weight:700;color:{color};margin-bottom:0.35rem'>{value}</div>
        <div style='font-size:0.9rem;color:#334155'>{explanation}</div>
    </div>""", unsafe_allow_html=True)


def _explain_selected_outlier(entry):
    selected = entry.selected_outlier_method
    rows = pd.DataFrame([m.__dict__ for m in entry.outlier_methods])
    row = rows.loc[rows["method"] == selected].iloc[0]
    return f"O método selecionado foi **{OUTLIER_METHOD_LABELS.get(selected, selected)}** porque entregou a melhor combinação entre menor erro de validação e melhor aderência da PV prevista. Ele sinalizou {row['flagged_pct']:.2f}% dos pontos. {OUTLIER_METHOD_HELP.get(selected, '')}"


def _model_reading_text(model_result):
    return (
        f"RMSE={model_result.validation_rmse:.4f}: menor é melhor. "
        f"FIT={model_result.validation_fit_pct:.1f}%: indica o quanto o modelo reproduziu a forma da PV. "
        f"R²={model_result.validation_r2:.3f}: mostra quanta variabilidade da PV foi explicada pelo modelo."
    )


def _simulate_single(entry, tuning: PIDTuning, step_size: float, horizon_s: float):
    eq = entry.equivalent_model
    direct_action = bool(eq.gain >= 0)
    result = simulate_closed_loop(
        eq.to_fopdt(),
        tuning,
        SimulationConfig(
            horizon=horizon_s,
            dt=1.0,
            setpoint=step_size,
            direct_action=direct_action,
        ),
    )
    return {
        "tuning": tuning,
        "simulation": result,
        "direct_action": direct_action,
        "error_formula": "e = SP - PV" if direct_action else "e = PV - SP",
        "baseline_pv": float(entry.clean_data["pv"].median()) if len(entry.clean_data) else 0.0,
    }


def _build_comparison_payloads(entry, step_size, horizon_s, current_pid_enabled, current_mode, cur_vals):
    payloads = dict(entry.simulation_results)

    if current_pid_enabled:
        if current_mode == "time_constants":
            tuning = PIDTuning.from_time_constants(
                name="PID atual da malha",
                controller_type=cur_vals["controller_type"],
                kc=cur_vals["kc"],
                ti=cur_vals["ti"],
                td=cur_vals["td"],
                method="Atual",
            )
        else:
            tuning = PIDTuning.from_parallel_gains(
                name="PID atual da malha",
                controller_type=cur_vals["controller_type"],
                kc=cur_vals["kc"],
                ki=cur_vals["ki"],
                kd=cur_vals["kd"],
                method="Atual",
            )
        payloads[tuning.name] = _simulate_single(entry, tuning, step_size, horizon_s)
        st.session_state.current_pid_tuning = tuning

    if st.session_state.manual_tuning is not None:
        payloads[st.session_state.manual_tuning.name] = _simulate_single(entry, st.session_state.manual_tuning, step_size, horizon_s)

    return payloads


def _comparison_metrics_df(payloads):
    rows = []
    for name, payload in payloads.items():
        tuning = payload["tuning"]
        metrics = payload["simulation"].metrics
        rows.append({
            "Método": name,
            "Família": getattr(tuning, "method", "-"),
            "Tipo": tuning.controller_type,
            "Kc (ganho do controlador)": tuning.kc,
            "Ti (s)": None if math.isinf(tuning.ti) else tuning.ti,
            "Ki (1/s)": tuning.ki,
            "Td (s)": tuning.td,
            "Kd": tuning.kd,
            "Overshoot (%)": metrics["overshoot_pct"],
            "Settling (s)": metrics["settling_time"],
            "IAE": metrics["IAE"],
            "ISE": metrics["ISE"],
            "ITAE": metrics["ITAE"],
            "TV(MV)": metrics["total_variation_mv"],
        })
    return pd.DataFrame(rows)


def _plot_pv_comparison(entry, payloads, selected_names):
    fig = go.Figure()
    baseline_pv = float(entry.clean_data["pv"].median()) if len(entry.clean_data) else 0.0
    sp_line = None
    for idx, name in enumerate(selected_names):
        frame = _abs_sim_frame(entry, payloads[name])
        color = COMPARE_PALETTE[idx % len(COMPARE_PALETTE)]
        fig.add_trace(go.Scatter(x=frame["time_min"], y=frame["pv_abs"], name=name, line=dict(width=2.6, color=color)))
        if sp_line is None:
            sp_line = frame
    if sp_line is not None:
        fig.add_trace(go.Scatter(x=sp_line["time_min"], y=sp_line["sp_abs"], name="SP previsto", line=dict(dash="dash", width=2.4, color=PRIMARY_COLORS["sp"])))
        final_sp = float(sp_line["sp_abs"].iloc[-1])
        band = max(abs(final_sp - baseline_pv) * 0.02, 1e-6)
        fig.add_hrect(y0=final_sp - band, y1=final_sp + band, line_width=0, fillcolor="#86efac", opacity=0.12, annotation_text="banda de acomodação ±2%", annotation_position="top left")
    fig.add_hline(y=baseline_pv, line_dash="dot", line_color="#334155", annotation_text="PV inicial")
    fig.update_layout(
        height=520,
        title="Resposta prevista da PV em unidades reais",
        xaxis_title="Tempo (min)",
        yaxis_title="PV",
        legend_title="Sintonia",
        hovermode="x unified",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        margin=dict(l=20, r=20, t=60, b=20),
    )
    fig.update_xaxes(showgrid=True, gridcolor="#e5e7eb")
    fig.update_yaxes(showgrid=True, gridcolor="#e5e7eb")
    return fig


def _plot_mv_comparison(entry, payloads, selected_names):
    fig = go.Figure()
    for idx, name in enumerate(selected_names):
        frame = _abs_sim_frame(entry, payloads[name])
        fig.add_trace(go.Scatter(x=frame["time_min"], y=frame["mv"], name=name, line=dict(width=2.3, color=COMPARE_PALETTE[idx % len(COMPARE_PALETTE)])))
    fig.update_layout(
        height=390,
        title="Esforço previsto da MV / OUT",
        xaxis_title="Tempo (min)",
        yaxis_title="MV / OUT",
        hovermode="x unified",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        margin=dict(l=20, r=20, t=55, b=20),
    )
    fig.update_xaxes(showgrid=True, gridcolor="#e5e7eb")
    fig.update_yaxes(showgrid=True, gridcolor="#e5e7eb")
    return fig


def _plot_error_comparison(entry, payloads, selected_names):
    fig = go.Figure()
    for idx, name in enumerate(selected_names):
        frame = _abs_sim_frame(entry, payloads[name])
        fig.add_trace(go.Scatter(x=frame["time_min"], y=frame["error"], name=name, line=dict(width=2.3, color=COMPARE_PALETTE[idx % len(COMPARE_PALETTE)])))
    fig.add_hline(y=0.0, line_dash="dash", line_color="#94a3b8")
    fig.update_layout(
        height=390,
        title="Erro previsto para cada sintonia",
        xaxis_title="Tempo (min)",
        yaxis_title="Erro",
        hovermode="x unified",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        margin=dict(l=20, r=20, t=55, b=20),
    )
    fig.update_xaxes(showgrid=True, gridcolor="#e5e7eb")
    fig.update_yaxes(showgrid=True, gridcolor="#e5e7eb")
    return fig


def _plot_model_metric_bars(entry):
    df = pd.DataFrame([{
        "Modelo": m.model_name,
        "RMSE": m.validation_rmse,
        "FIT": m.validation_fit_pct,
        "R2": m.validation_r2,
    } for m in entry.model_results])
    fig = make_subplots(rows=1, cols=2, subplot_titles=("RMSE de validação", "FIT de validação"))
    fig.add_trace(go.Bar(x=df["Modelo"], y=df["RMSE"], marker_color="#2563eb", name="RMSE"), row=1, col=1)
    fig.add_trace(go.Bar(x=df["Modelo"], y=df["FIT"], marker_color="#059669", name="FIT"), row=1, col=2)
    fig.update_layout(height=380, showlegend=False, plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", margin=dict(l=20, r=20, t=60, b=20))
    fig.update_yaxes(showgrid=True, gridcolor="#e5e7eb")
    return fig


def _rank_tuning_rows(metrics_df):
    if metrics_df.empty:
        return metrics_df
    df = metrics_df.copy()
    for col in ["IAE", "ISE", "ITAE", "TV(MV)", "Overshoot (%)", "Settling (s)"]:
        vals = pd.to_numeric(df[col], errors="coerce")
        finite = vals.replace([np.inf, -np.inf], np.nan)
        lo, hi = np.nanmin(finite), np.nanmax(finite)
        if np.isnan(lo) or np.isnan(hi) or abs(hi - lo) < 1e-12:
            df[f"score_{col}"] = 0.0
        else:
            df[f"score_{col}"] = (finite - lo) / (hi - lo)
    df["score_total"] = (0.32 * df["score_IAE"] + 0.10 * df["score_ISE"] + 0.18 * df["score_ITAE"] + 0.18 * df["score_TV(MV)"] + 0.12 * df["score_Overshoot (%)"] + 0.10 * df["score_Settling (s)"])
    df = df.sort_values(["score_total", "IAE", "TV(MV)"]).reset_index(drop=True)
    df.insert(0, "Ranking", np.arange(1, len(df) + 1))
    df["Leitura prática"] = np.where(df["Ranking"] == 1, "Melhor compromisso entre erro, rapidez e esforço.", np.where(df["Ranking"] == 2, "Boa alternativa para teste em campo.", "Mais agressiva ou mais lenta; usar com cautela."))
    drop_cols = [c for c in df.columns if c.startswith("score_")]
    return df.drop(columns=drop_cols)


with st.sidebar:
    st.header("Fluxo recomendado")
    st.write(
        "1. Carregue um histórico.\n"
        "2. Veja o pré-gráfico com SP, PV e OUT.\n"
        "3. Exclua trechos ruins por janela de tempo, se necessário.\n"
        "4. Escolha a limpeza de outliers.\n"
        "5. Compare os modelos.\n"
        "6. Compare as sintonias e teste Kc, Ti e Td manualmente.\n"
        "7. Gere o relatório Word."
    )
    st.markdown("---")
    st.write(
        "**O que a v10 acrescenta**\n"
        "- correção do erro de integração com NumPy no Streamlit Cloud\n"
        "- pré-visualização completa de SP, PV e OUT\n"
        "- janelas de exclusão manual antes da análise\n"
        "- curva real vs prevista por modelo\n"
        "- teste manual de sintonia\n"
        "- seleção de janela com mouse e recorte exato por data/hora\n"
        "- leitura didática das métricas e ranking prático das sintonias"
    )

uploaded = st.file_uploader("Carregue um CSV ou Excel", type=["csv", "xlsx", "xls"])
if uploaded is None:
    st.info("Carregue um arquivo para começar.")
    st.stop()

_reset_upload_state(uploaded.name)
suffix = Path(uploaded.name).suffix.lower()
raw_df = pd.read_excel(uploaded) if suffix in [".xlsx", ".xls"] else pd.read_csv(uploaded)
st.dataframe(raw_df.head(10), use_container_width=True)

columns = list(raw_df.columns)
st.subheader("1) Mapeamento das colunas")
c1, c2, c3, c4 = st.columns(4)
time_col = c1.selectbox("Tempo", columns, index=0)
pv_col = c2.selectbox("PV", columns, index=min(1, len(columns) - 1))
sp_col = c3.selectbox("SP", ["<não usar>"] + columns, index=min(3, len(columns)))
mv_col = c4.selectbox("MV / OUT", ["<não usar>"] + columns, index=min(4, len(columns)))
sp_col = None if sp_col == "<não usar>" else sp_col
mv_col = None if mv_col == "<não usar>" else mv_col

preview_df, preview_is_datetime = _standardize_preview_df(raw_df, time_col, pv_col, sp_col, mv_col)

st.subheader("2) Pré-visualização do histórico e exclusão manual")
st.caption(
    "Use este gráfico para localizar visualmente picos, quedas, troca de grade, startup, lavagem ou qualquer trecho ruim. "
    "Você pode excluir uma janela inteira antes de rodar a análise robusta, usando mouse, slider ou digitando início e fim com precisão."
)

preview_fig = _make_preload_figure(preview_df, st.session_state.manual_exclusion_windows)
if HAS_PLOTLY_EVENTS:
    st.markdown("**Seleção com o mouse**: use a ferramenta de box select no gráfico. Depois clique em **Criar janela a partir da seleção**.")
    selected_points = plotly_events(preview_fig, select_event=True, click_event=False, hover_event=False, override_height=620 if 'mv' in preview_df.columns else 450, key='preload_select_v10')
    if selected_points:
        xs = []
        for pt in selected_points:
            x = pt.get('x')
            if x is None:
                continue
            try:
                xs.append(pd.to_datetime(x))
            except Exception:
                try:
                    xs.append(float(x))
                except Exception:
                    pass
        if xs:
            xs_sorted = sorted(xs)
            st.session_state.selection_candidate = {'start': _serialize_bound(xs_sorted[0]), 'end': _serialize_bound(xs_sorted[-1])}
            st.success(f"Trecho selecionado no mouse: {xs_sorted[0]} até {xs_sorted[-1]}")
else:
    st.plotly_chart(preview_fig, use_container_width=True)
    st.info("Instalando o pacote opcional 'streamlit-plotly-events', a ferramenta passa a aceitar recorte diretamente com o mouse.")

if len(preview_df) >= 2:
    tmin = preview_df['time'].iloc[0]
    tmax = preview_df['time'].iloc[-1]
    st.markdown("### Formas de criar uma janela de exclusão")
    method_tabs = st.tabs(["1. Pelo mouse", "2. Pelo slider", "3. Digitando início e fim"])

    with method_tabs[0]:
        if st.session_state.selection_candidate is not None:
            candidate = st.session_state.selection_candidate
            st.write(f"Trecho candidato: **{candidate['start']}** até **{candidate['end']}**")
            c1, c2 = st.columns([1,1])
            if c1.button("Criar janela a partir da seleção", use_container_width=True):
                st.session_state.manual_exclusion_windows.append(candidate)
                st.session_state.selection_candidate = None
                st.rerun()
            if c2.button("Descartar seleção do mouse", use_container_width=True):
                st.session_state.selection_candidate = None
                st.rerun()
        else:
            st.write("Faça uma seleção no gráfico para habilitar esta opção.")

    with method_tabs[1]:
        if preview_is_datetime:
            span = tmax - tmin
            delta = span / 30 if span > timedelta(seconds=0) else timedelta(minutes=5)
            default_end = min(tmax, tmin + max(delta, timedelta(minutes=5)))
            selected_window = st.slider(
                "Janela para excluir pelo slider",
                min_value=tmin.to_pydatetime(),
                max_value=tmax.to_pydatetime(),
                value=(tmin.to_pydatetime(), default_end.to_pydatetime()),
                format="DD/MM/YY HH:mm:ss",
                key='slider_exclusion_v10'
            )
            slider_start, slider_end = pd.Timestamp(selected_window[0]), pd.Timestamp(selected_window[1])
        else:
            span = float(tmax - tmin)
            delta = span / 30 if span > 0 else 1.0
            default_end = min(float(tmax), float(tmin) + max(delta, 1.0))
            slider_start, slider_end = st.slider(
                "Janela para excluir pelo slider",
                min_value=float(tmin),
                max_value=float(tmax),
                value=(float(tmin), float(default_end)),
                key='slider_numeric_v10'
            )
        if st.button("Adicionar janela do slider", use_container_width=True, key='add_slider_window'):
            if slider_end > slider_start:
                st.session_state.manual_exclusion_windows.append({"start": _serialize_bound(slider_start), "end": _serialize_bound(slider_end)})
                st.rerun()

    with method_tabs[2]:
        if preview_is_datetime:
            d1, t1, d2, t2 = st.columns(4)
            start_date = d1.date_input("Data início", value=tmin.date(), key='manual_start_date')
            start_time = t1.time_input("Hora início", value=tmin.to_pydatetime().time(), step=1, key='manual_start_time')
            end_date = d2.date_input("Data fim", value=min(tmax.date(), tmin.date()), key='manual_end_date')
            end_time = t2.time_input("Hora fim", value=min(tmax.to_pydatetime(), (tmin + timedelta(minutes=5)).to_pydatetime()).time(), step=1, key='manual_end_time')
            exact_start = pd.Timestamp.combine(start_date, start_time)
            exact_end = pd.Timestamp.combine(end_date, end_time)
        else:
            n1, n2 = st.columns(2)
            exact_start = n1.number_input("Início exato", value=float(tmin), format="%.6f", key='manual_numeric_start')
            exact_end = n2.number_input("Fim exato", value=float(min(tmax, tmin + 1)), format="%.6f", key='manual_numeric_end')
        if st.button("Adicionar janela digitada", use_container_width=True, key='add_exact_window'):
            if exact_end > exact_start:
                st.session_state.manual_exclusion_windows.append({"start": _serialize_bound(exact_start), "end": _serialize_bound(exact_end)})
                st.rerun()

    e1, e2 = st.columns([1,1])
    if e1.button("Limpar todas as janelas", use_container_width=True):
        st.session_state.manual_exclusion_windows = []
        st.session_state.selection_candidate = None
        st.rerun()
    if e2.button("Remover última janela", use_container_width=True):
        if st.session_state.manual_exclusion_windows:
            st.session_state.manual_exclusion_windows.pop()
            st.rerun()

    if st.session_state.manual_exclusion_windows:
        st.markdown("### Janelas de exclusão ativas")
        st.dataframe(_format_window_table(st.session_state.manual_exclusion_windows, preview_is_datetime), use_container_width=True)
        filtered_preview_src, removed_preview = _apply_manual_exclusions(raw_df, time_col, st.session_state.manual_exclusion_windows)
        st.warning(f"Exclusões manuais ativas: {len(st.session_state.manual_exclusion_windows)} janela(s), {removed_preview} linha(s) removida(s) antes da análise.")

st.subheader("3) Metadados da visita")
m1, m2, m3, m4 = st.columns(4)
client = m1.text_input("Cliente", "Klabin")
site = m2.text_input("Planta", "Puma")
loop_name = m3.text_input("Nome da malha", "Malha 01")
loop_tag = m4.text_input("Tag", "TAG-001")
m5, m6, m7 = st.columns(3)
loop_type = m5.selectbox("Tipo de malha", ["flow", "pressure", "consistency", "specific_energy", "level", "basis_weight", "moisture", "other"], index=2)
controller_type = m6.selectbox("Tipo de controlador para as propostas", ["PI", "PID"], index=0)
step_size = m7.number_input("Degrau de SP para a simulação", value=0.02, format="%.4f")

st.subheader("4) Limpeza de outliers e modelagem")
a1, a2, a3, a4 = st.columns(4)
outlier_method = a1.selectbox("Método de outliers", list(OUTLIER_METHOD_LABELS.keys()), format_func=lambda x: OUTLIER_METHOD_LABELS[x], index=0)
resample_rule = a2.selectbox("Reamostragem para modelagem", ["30s", "60s", "120s"], index=1)
apply_to = a3.selectbox("Aplicar filtro em", ["pv_mv", "pv", "mv", "none"], index=0, format_func=lambda x: {"pv_mv": "PV e MV", "pv": "PV", "mv": "MV", "none": "Nenhum"}[x])
model_family = a4.selectbox("Modelo usado para sintonia", list(MODEL_LABELS.keys()), format_func=lambda x: MODEL_LABELS[x], index=0)

b1, b2, b3, b4 = st.columns(4)
outlier_strategy = b1.selectbox("Tratamento dos pontos sinalizados", ["interpolate", "drop"], format_func=lambda x: "Interpolar" if x == "interpolate" else "Excluir", index=0)
aggressiveness = b2.slider("Intensidade da limpeza", min_value=0.5, max_value=3.0, value=1.6, step=0.1)
passes = b3.selectbox("Número de passadas", [1, 2, 3], index=2)
tuning_selection = b4.selectbox("Métodos de sintonia", list(TUNING_METHOD_LABELS.keys()), format_func=lambda x: TUNING_METHOD_LABELS[x], index=0)

c1, c2, c3 = st.columns(3)
mv_min = c1.number_input("Limite mínimo da MV", value=0.0, format="%.3f")
mv_max = c2.number_input("Limite máximo da MV", value=100.0, format="%.3f")
sim_horizon_min = c3.number_input("Horizonte de simulação (min)", value=60.0, min_value=5.0, step=5.0)

st.subheader("5) PID atual da malha — opcional")
pid_enabled = st.checkbox("Incluir PID atual na comparação", value=False)
pid_mode = st.radio("Forma dos parâmetros", ["time_constants", "parallel_gains"], horizontal=True, format_func=lambda x: "Kc, Ti, Td" if x == "time_constants" else "Kc, Ki, Kd")
p1, p2, p3, p4 = st.columns(4)
cur_controller_type = p1.selectbox("Tipo do PID atual", ["PI", "PID"], index=0)
if pid_mode == "time_constants":
    cur_kc = p2.number_input("Kc atual", value=1.0, format="%.6f")
    cur_ti = p3.number_input("Ti atual (s)", value=100.0, format="%.3f")
    cur_td = p4.number_input("Td atual (s)", value=0.0, format="%.3f")
    current_vals = {"controller_type": cur_controller_type, "kc": cur_kc, "ti": cur_ti, "td": cur_td}
else:
    cur_kc = p2.number_input("Kc atual", value=1.0, format="%.6f")
    cur_ki = p3.number_input("Ki atual (1/s)", value=0.01, format="%.6f")
    cur_kd = p4.number_input("Kd atual", value=0.0, format="%.6f")
    current_vals = {"controller_type": cur_controller_type, "kc": cur_kc, "ki": cur_ki, "kd": cur_kd}

run = st.button("Rodar análise", use_container_width=True)

if run:
    analysis_source_df, removed_manual = _apply_manual_exclusions(raw_df, time_col, st.session_state.manual_exclusion_windows)
    meta = {
        "client": client,
        "site": site,
        "loop_name": loop_name,
        "loop_tag": loop_tag,
        "loop_type": loop_type,
        "controller_type": controller_type,
        "resample_rule": resample_rule,
        "manual_exclusion_windows": list(st.session_state.manual_exclusion_windows),
        "manual_removed_rows": removed_manual,
    }
    entry = analyze_loop(
        raw_df=analysis_source_df,
        meta=meta,
        time_col=time_col,
        pv_col=pv_col,
        sp_col=sp_col,
        mv_col=mv_col,
        outlier_method=outlier_method,
        resample_rule=resample_rule,
        apply_to=apply_to,
        model_family=model_family,
        tuning_selection=tuning_selection,
        controller_type=controller_type,
        step_size=step_size,
        mv_limits=(mv_min, mv_max),
        aggressiveness=aggressiveness,
        passes=passes,
        outlier_strategy=outlier_strategy,
    )
    st.session_state.last_entry = entry
    st.session_state.last_report_bytes = None

entry = st.session_state.last_entry
if entry is not None:
    st.subheader("Resultado")
    conv = controller_convention_text(entry.equivalent_model.gain)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Nota", f"{entry.loop_score:.1f}/10")
    c2.metric("Classificação", entry.grade)
    c3.metric("Outlier selecionado", OUTLIER_METHOD_LABELS.get(entry.selected_outlier_method, entry.selected_outlier_method))
    c4.metric("Modelo-base", entry.selected_model_name)
    c5.metric("Convenção do erro", conv["error_formula"])

    st.info(conv["note"])
    removed_manual = int(entry.meta.get("manual_removed_rows", 0))
    if removed_manual > 0:
        st.warning(f"Antes da análise robusta, {removed_manual} linha(s) foram removida(s) por exclusão manual de janela de tempo.")

    tabs = st.tabs(["Resumo executivo", "Qualidade do dado", "Modelagem", "Sintonia e simulação", "Relatório"])

    with tabs[0]:
        st.markdown("### Leitura executiva para o cliente")
        col_a, col_b = st.columns([1.15, 1])
        with col_a:
            st.markdown("**Por que a nota ficou assim**")
            for reason in entry.reasons:
                st.write("- " + reason)
            if entry.strengths:
                st.markdown("**Pontos positivos**")
                for strength in entry.strengths:
                    st.write("- " + strength)
        with col_b:
            score_color = "#dc2626" if entry.loop_score < 5.5 else "#d97706" if entry.loop_score < 7.5 else "#16a34a"
            _metric_card("Nota final", f"{entry.loop_score:.1f}/10", "Combina erro, variabilidade, esforço da MV e permanência próxima ao alvo.", color=score_color)

        met = entry.performance_metrics
        k1, k2, k3 = st.columns(3)
        with k1:
            _metric_card("RMSE SP-PV", f"{met['rmse']:.4f}", "Quanto menor, menor o erro global entre alvo e variável de processo.")
        with k2:
            _metric_card("Desvio padrão da PV", f"{met['pv_std']:.4f}", "Mostra o nível de oscilação da variável ao longo do período analisado.")
        with k3:
            _metric_card("Movimentação média da MV", f"{met['mv_move_mean']:.4f}", "Mostra o quanto o atuador trabalhou para sustentar a malha.")

        k4, k5, k6 = st.columns(3)
        with k4:
            _metric_card("PV dentro de ±0,05", f"{met['within_005_pct']:.1f}%", "Faixa mais exigente de qualidade fina da regulação.")
        with k5:
            _metric_card("PV dentro de ±0,10", f"{met['within_010_pct']:.1f}%", "Indica por quanto tempo a variável ficou realmente perto do alvo.")
        with k6:
            _metric_card("Saturação da MV", f"{0 if pd.isna(met['sat_frac_pct']) else met['sat_frac_pct']:.2f}%", "Mostra se o atuador ficou encostando nos limites e perdendo autoridade.")

        st.markdown("### Como ler a nota")
        st.dataframe(_score_explanation_df(entry), use_container_width=True, hide_index=True)

    with tabs[1]:
        st.markdown("### Dados brutos, janelas removidas e dados limpos")
        st.plotly_chart(_make_raw_clean_figure(entry), use_container_width=True)
        st.info(_explain_selected_outlier(entry))

        outlier_df = pd.DataFrame([m.__dict__ for m in entry.outlier_methods])
        outlier_df["method_code"] = outlier_df["method"]
        outlier_df["Método"] = outlier_df["method"].map(lambda x: OUTLIER_METHOD_LABELS.get(x, x))
        outlier_df["Quando usar"] = outlier_df["method_code"].map(lambda x: OUTLIER_METHOD_HELP.get(x, ""))
        outlier_df = outlier_df.rename(columns={
            "flagged_pct": "% sinalizado",
            "flagged_points": "Pontos sinalizados",
            "validation_rmse": "RMSE validação",
            "validation_fit_pct": "FIT validação (%)",
            "validation_r2": "R² validação",
        })[["Método", "% sinalizado", "Pontos sinalizados", "RMSE validação", "FIT validação (%)", "R² validação", "Quando usar"]]
        st.dataframe(outlier_df, use_container_width=True, hide_index=True)
        st.caption(
            f"Configuração usada: intensidade={entry.outlier_config['aggressiveness']:.1f}; "
            f"passadas={entry.outlier_config['passes']}; tratamento={'Interpolar' if entry.outlier_config['strategy']=='interpolate' else 'Excluir'}; "
            f"aplicar em={entry.outlier_config['apply_to']}."
        )

    with tabs[2]:
        st.markdown("### Comparação dos modelos")
        st.plotly_chart(_plot_model_metric_bars(entry), use_container_width=True)
        st.markdown(
            f"**Como ler as métricas de modelagem:** RMSE menor é melhor; FIT maior é melhor; R² mais próximo de 1 é melhor. "
            f"O modelo-base escolhido foi **{entry.selected_model_name}** porque apresentou a melhor combinação dessas métricas para este histórico."
        )
        model_df = pd.DataFrame([
            {
                "Modelo": m.model_name,
                "RMSE validação": m.validation_rmse,
                "FIT validação (%)": m.validation_fit_pct,
                "R² validação": m.validation_r2,
                "Leitura didática": _model_reading_text(m),
            }
            for m in entry.model_results
        ])
        st.dataframe(model_df, use_container_width=True, hide_index=True)

        validation_tabs = st.tabs([m.model_name for m in entry.model_results])
        for tab, model_result in zip(validation_tabs, entry.model_results):
            with tab:
                dfv = entry.model_validation_series[model_result.model_name]
                fig_val = go.Figure()
                fig_val.add_trace(go.Scatter(x=dfv["time"], y=dfv["pv_real"], name="PV real", line=dict(width=2.2, color=PRIMARY_COLORS['pv'])))
                fig_val.add_trace(go.Scatter(x=dfv["time"], y=dfv["pv_pred"], name="PV prevista", line=dict(width=2.0, color="#60a5fa")))
                fig_val.update_layout(
                    height=450,
                    xaxis_title="Tempo",
                    yaxis_title="PV",
                    title=f"PV real x PV prevista — {model_result.model_name}",
                    hovermode="x unified",
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff",
                    margin=dict(l=20, r=20, t=55, b=20),
                )
                fig_val.update_xaxes(showgrid=True, gridcolor="#e5e7eb")
                fig_val.update_yaxes(showgrid=True, gridcolor="#e5e7eb")
                st.plotly_chart(fig_val, use_container_width=True)
                st.caption(_model_reading_text(model_result))

        st.markdown("### Modelo equivalente usado para a sintonia")
        e1, e2, e3, e4 = st.columns(4)
        e1.metric("Modelo de origem", entry.equivalent_model.source_model)
        e2.metric("Ganho de processo |K|", f"{abs(entry.equivalent_model.gain):.6f}")
        e3.metric("Tau (s)", f"{entry.equivalent_model.tau:.1f}")
        e4.metric("Tempo morto (s)", f"{entry.equivalent_model.dead_time:.1f}")
        st.info(f"Para manter o ganho do controlador positivo e coerente com o sinal do processo, a convenção sugerida é **{conv['error_formula']}**.")

    with tabs[3]:
        st.markdown("### Métodos de sintonia comparados")
        base_tune_df = entry.tuning_table.copy()
        if not base_tune_df.empty:
            show_df = base_tune_df[["name", "method", "controller_type", "kc", "pb_percent_if_normalized", "ti_seconds", "ki_per_s", "td"]].rename(
                columns={
                    "name": "Método",
                    "method": "Família",
                    "controller_type": "Tipo",
                    "kc": "Kc (ganho do controlador)",
                    "pb_percent_if_normalized": "PB equivalente (%) se normalizado",
                    "ti_seconds": "Ti (s)",
                    "ki_per_s": "Ki (1/s)",
                    "td": "Td (s)",
                }
            )
            st.dataframe(show_df, use_container_width=True, hide_index=True)
        st.info(
            "Kc é o ganho do controlador, não banda proporcional. Ti e Td estão em segundos. Ki = Kc/Ti em 1/s. "
            "A PB equivalente só faz sentido quando PV e MV estiverem normalizadas em percentagem."
        )
        st.caption("Nesta versão o software compara 6 candidatos de sintonia quando você escolhe 'Comparar todos': IMC/SIMC robusto, IMC/SIMC recomendado, Ziegler-Nichols, Cohen-Coon, CHR 0% overshoot e CHR 20% overshoot.")

        st.markdown("### Teste manual de sintonia")
        if not entry.tuning_table.empty:
            default_row = entry.tuning_table.iloc[0]
            default_kc = float(default_row["kc"])
            default_ti = float(default_row["ti_seconds"])
            default_td = float(default_row["td"])
        else:
            default_kc, default_ti, default_td = 1.0, 100.0, 0.0
        q1, q2, q3, q4, q5 = st.columns(5)
        manual_name = q1.text_input("Nome do teste manual", value="Teste manual")
        manual_type = q2.selectbox("Tipo do controlador manual", ["PI", "PID"], index=0)
        manual_kc = q3.number_input("Kc manual", value=default_kc, format="%.6f")
        manual_ti = q4.number_input("Ti manual (s)", value=default_ti, format="%.3f")
        manual_td = q5.number_input("Td manual (s)", value=0.0 if manual_type == "PI" else default_td, format="%.3f")
        add_manual = st.button("Adicionar/atualizar teste manual")
        if add_manual:
            st.session_state.manual_tuning = PIDTuning.from_time_constants(
                name=manual_name,
                controller_type=manual_type,
                kc=manual_kc,
                ti=manual_ti,
                td=manual_td,
                method="Manual",
            )
            st.success("Teste manual adicionado à comparação.")

        payloads = _build_comparison_payloads(
            entry,
            step_size=step_size,
            horizon_s=float(sim_horizon_min) * 60.0,
            current_pid_enabled=pid_enabled,
            current_mode=pid_mode,
            cur_vals=current_vals,
        )
        available_names = list(payloads.keys())
        selected_names = st.multiselect("Quais curvas você quer comparar?", available_names, default=available_names)
        if selected_names:
            st.plotly_chart(_plot_pv_comparison(entry, payloads, selected_names), use_container_width=True)
            st.caption("Leitura sugerida: primeiro compare qual curva chega ao alvo com menor erro; depois observe se isso exigiu MV excessivamente agressiva.")
            g1, g2 = st.columns(2)
            with g1:
                st.plotly_chart(_plot_mv_comparison(entry, payloads, selected_names), use_container_width=True)
                st.info("**Por que o esforço da MV importa?** Uma MV muito agitada pode causar desgaste, hunting e instabilidade operacional mesmo quando a PV parece boa.")
            with g2:
                st.plotly_chart(_plot_error_comparison(entry, payloads, selected_names), use_container_width=True)
                st.info("**Por que o erro previsto importa?** Porque ele mostra não apenas se a PV chega ao alvo, mas quão rápido e com quanta folga ela faz isso ao longo do tempo.")

            metrics_df = _comparison_metrics_df({k: payloads[k] for k in selected_names})
            ranked_df = _rank_tuning_rows(metrics_df)
            st.markdown("### Ranking prático das sintonias")
            st.dataframe(ranked_df, use_container_width=True, hide_index=True)
            st.caption("Ranking calculado a partir de erro integrado, rapidez, overshoot e esforço da MV. A ideia é apoiar a decisão de campo, não substituir o julgamento de processo e segurança operacional.")

            st.markdown("### O que significam essas métricas")
            explain_rows = pd.DataFrame([{"Métrica": k, "Leitura simples": v} for k, v in SIM_METRIC_HELP.items()])
            st.dataframe(explain_rows, use_container_width=True, hide_index=True)
    with tabs[4]:
        c1, c2, c3 = st.columns(3)
        if c1.button("Adicionar ao portfólio", use_container_width=True):
            st.session_state.portfolio.append(entry)
            st.success("Malha adicionada ao portfólio.")
        if c2.button("Gerar relatório desta malha", use_container_width=True):
            tmp = Path("report_single_v9.docx")
            build_report_docx([entry], tmp)
            st.session_state.last_report_bytes = tmp.read_bytes()
            tmp.unlink(missing_ok=True)
        if c3.button("Gerar relatório do portfólio", use_container_width=True):
            package = st.session_state.portfolio if st.session_state.portfolio else [entry]
            tmp = Path("report_portfolio_v9.docx")
            build_report_docx(package, tmp)
            st.session_state.last_report_bytes = tmp.read_bytes()
            tmp.unlink(missing_ok=True)

if st.session_state.last_report_bytes is not None:
    st.download_button(
        "Baixar relatório Word",
        st.session_state.last_report_bytes,
        file_name="pid_tuner_report_v10.docx",
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
