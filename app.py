import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from motor_wfm import (
    agents_required, delay_q, asa,
    calcular_shrinkage, otimizar_turnos, processar_arquivo_operacao,
    gerar_pausas_nr17
)

st.set_page_config(
    page_title="Dimensionamento",
    page_icon="📊",
    layout="wide"
)

# --- ESTILO VISUAL (CARTÕES & BORDAS DA BARRA LATERAL) ---
st.markdown("""
<style>
div[data-testid="stMetric"] {
    background-color: #1E2129;
    border: 1px solid #303643;
    border-radius: 12px;
    padding: 16px 20px;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.25);
}
div[data-testid="stMetricLabel"] {
    font-size: 0.9rem;
    color: #A0A7B4;
}
div[data-testid="stMetricValue"] {
    font-size: 1.9rem;
    font-weight: 700;
}
section[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: #1E2129;
    border-radius: 10px;
    padding: 4px;
}
</style>
""", unsafe_allow_html=True)

# --- TÍTULO CENTRALIZADO ---
st.markdown(
    "<h1 style='text-align: center; margin-bottom: 35px;'>Dimensionamento</h1>",
    unsafe_allow_html=True
)

# --- BARRA LATERAL ---
with st.sidebar:
    # ITEM 1
    with st.container(border=True):
        st.header("1. Importar Relatório DAC")
        arquivo = st.file_uploader("Suba o arquivo da operação (frcst.xls / .xlsx)", type=["xls", "xlsx"])
        incluir_acw = st.checkbox("Incluir Pós-Atendimento e Hold no TMA", value=True)
        ignorar_fora_horario = st.checkbox("Desconsiderar chamadas fora de horário", value=True)

    # Carrega dados do arquivo se enviado
    if arquivo is not None:
        df_op = processar_arquivo_operacao(
            arquivo,
            incluir_acw_hold=incluir_acw,
            descontar_fora_horario=ignorar_fora_horario
        )
        vol_detectado = int(round(df_op["Volume_Util"].sum()))
        atend_total = df_op["Atendidas"].sum()
        tma_detectado = int(round(np.sum(df_op["TMA_Seg"] * df_op["Atendidas"]) / atend_total)) if atend_total > 0 else 500
    else:
        df_op = None
        vol_detectado = 15000
        tma_detectado = 520

    # ITEM 2
    with st.container(border=True):
        st.header("2. Premissas & Projeção")
        ns_alvo = st.slider("Nível de Serviço Alvo (%)", 50, 99, 96) / 100.0
        espera_alvo = st.number_input("Tempo Máx. Espera (segundos)", min_value=5, max_value=600, value=120, step=5)

        modo_vol = st.radio(
            "Volume para Dimensionar:",
            ["Usar Volume do Arquivo (c/ ajuste %)", "Digitar Volume Manual"],
            index=0
        )
        if modo_vol == "Usar Volume do Arquivo (c/ ajuste %)":
            crescimento_pct = st.number_input("Variação / Forecast (%)", min_value=-90.0, max_value=500.0, value=0.0, step=5.0)
            vol_dia = int(round(vol_detectado * (1 + crescimento_pct / 100.0)))
            st.caption(f"Volume base detectado: **{vol_detectado:,}** | Projetado: **{vol_dia:,}**")
        else:
            vol_dia = st.number_input("Volume Previsto Dia (ligações)", min_value=10, max_value=500000, value=max(10, vol_detectado), step=100)

        usar_tma_faixa = st.checkbox("Usar TMA específico de cada faixa horária", value=True)
        tma_global = st.number_input("TMA Global / Fallback (segundos)", min_value=30, max_value=3600, value=tma_detectado, step=10)
        intervalo_seg = st.selectbox("Intervalo (segundos)", [1800, 900], index=0)

    # ITEM 3
    with st.container(border=True):
        st.header("3. Pausas & Absenteísmo (Shrinkage)")
        with st.expander("Configurar Pausas (minutos na jornada)"):
            lanche = st.number_input("Lanche (min)", 0, 60, 20)
            banheiro = st.number_input("Banheiro (min)", 0, 60, 10)
            descanso = st.number_input("Descanso (min)", 0, 60, 10)
            ginastica = st.number_input("Ginástica (min)", 0, 60, 0)
            to_min = st.number_input("TO / Outros (min)", 0, 60, 0)
            vago = st.number_input("Vago / Absenteísmo (min)", 0, 120, 0)
            jornada_base = st.number_input("Jornada Base p/ Cálculo (min)", 180, 720, 300)

        shrinkage = calcular_shrinkage(lanche, banheiro, descanso, ginastica, to_min, vago, jornada_base)
        st.info(f"**Shrinkage Total:** {shrinkage:.2%}")

    # ITEM 4
    with st.container(border=True):
        st.header("4. Regras de Turnos & Quadro Real")
        modo_escala = st.radio(
            "Modo de Projeção:",