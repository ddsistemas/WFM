import os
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
    page_title="Flux - Workforce Management",
    page_icon="logo_flux.png" if os.path.exists("logo_flux.png") else "📊",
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

# --- LOGO E CABEÇALHO CENTRALIZADO ---
if os.path.exists("logo_flux.png"):
    c_esq, c_centro, c_dir = st.columns([1.2, 2, 1.2])
    with c_centro:
        st.image("logo_flux.png", use_container_width=True)
    st.markdown("<div style='margin-bottom: 25px;'></div>", unsafe_allow_html=True)
else:
    st.markdown(
        "<h1 style='text-align: center; margin-bottom: 35px;'>Flux - Workforce Management</h1>",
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
            ["Otimizar Escala (Ideal)", "Simular com Quadro Real", "Digitar Escala Manual"],
            index=0
        )
        duracoes = st.multiselect("Durações permitidas (horas)", [4, 5, 6, 7, 8, 12], default=[6])
        hora_ini, hora_fim = st.slider("Janela de Entrada dos Turnos", 0, 23, (8, 16))
        entradas_idx = [h * 2 for h in range(hora_ini, hora_fim + 1)]

# --- PREPARAÇÃO DOS VETORES DE CÁLCULO ---
if df_op is not None:
    horarios = df_op["Horário"].values
    pesos = df_op["Peso_Volume"].values
    tmas_arquivo = df_op["TMA_Seg"].values
else:
    horarios = np.array([f"{i // 2:02d}:{(i % 2) * 30:02d}" for i in range(48)])
    pesos = np.zeros(48)
    pesos[16:40] = [
        0.0303, 0.0334, 0.0453, 0.0483, 0.0549, 0.0522, 0.0557, 0.0488,
        0.0444, 0.0460, 0.0420, 0.0450, 0.0480, 0.0510, 0.0530, 0.0500,
        0.0470, 0.0440, 0.0410, 0.0380, 0.0350, 0.0300, 0.0150, 0.0017
    ]
    pesos = pesos / pesos.sum()
    tmas_arquivo = np.full(48, float(tma_global))

volumes = pesos * vol_dia
if usar_tma_faixa:
    tmas = np.where(tmas_arquivo > 0, tmas_arquivo, float(tma_global))
else:
    tmas = np.full(48, float(tma_global))

erlangs = (volumes * tmas) / intervalo_seg
nec_liquida = np.array([agents_required(e, ns_alvo, espera_alvo, t) for e, t in zip(erlangs, tmas)])
nec_bruta = np.where(volumes > 0, nec_liquida / (1.0 - shrinkage), 0.0)

# --- DEFINIÇÃO DA ESCALA (IDEAL, MANUAL OU REAL) ---
df_escala_ideal, escalados_ideal = otimizar_turnos(nec_bruta, entradas_idx, duracoes)

if modo_escala == "Otimizar Escala (Ideal)":
    df_escala = df_escala_ideal
    escalados = escalados_ideal

elif modo_escala == "Digitar Escala Manual":
    dur_padrao = duracoes[0] if duracoes else 6

    with st.sidebar:
        with st.container(border=True):
            st.subheader("Escala Real por Entrada")
            st.caption(f"Digite o total de operadores (turno padrão: {dur_padrao}h):")
            if not df_escala_ideal.empty:
                base_manual = df_escala_ideal[["Entrada", "Operadores"]].copy()
            else:
                base_manual = pd.DataFrame({
                    "Entrada": [f"{h:02d}:00" for h in range(hora_ini, hora_fim + 1)],
                    "Operadores": [0] * (hora_fim - hora_ini + 1)
                })

            df_manual_edit = st.data_editor(
                base_manual,
                use_container_width=True,
                hide_index=True,
                num_rows="dynamic",
                key="editor_escala_manual"
            )

    df_manual_calc = df_manual_edit.copy()
    df_manual_calc["Operadores"] = pd.to_numeric(df_manual_calc["Operadores"], errors="coerce").fillna(0).astype(int)
    df_manual_calc["Dur_Num"] = dur_padrao
    df_manual_calc["Duração"] = f"{dur_padrao}h"
    df_manual_calc["Horas Totais"] = df_manual_calc["Operadores"] * df_manual_calc["Dur_Num"]

    escalados = np.zeros(48)
    for _, row in df_manual_calc.iterrows():
        entrada_txt = str(row["Entrada"]).strip()
        if ":" in entrada_txt:
            h_str = entrada_txt.split(":")
            ini = int(h_str[0]) * 2 + (1 if int(h_str[1]) >= 30 else 0)
            dur_slots = int(row["Dur_Num"]) * 2
            fim = min(48, ini + dur_slots)
            escalados[ini:fim] += int(row["Operadores"])

    df_escala = df_manual_calc[["Entrada", "Duração", "Operadores", "Horas Totais"]]

else:
    with st.sidebar:
        with st.container(border=True):
            st.subheader("Quadro Real Disponível")
            total_ideal = int(df_escala_ideal["Operadores"].sum()) if not df_escala_ideal.empty else 0
            total_previsto = st.number_input(
                "Total de Agentes Previstos (HC Real)",
                min_value=1,
                max_value=5000,
                value=max(1, total_ideal),
                step=1
            )

    if not df_escala_ideal.empty and total_ideal > 0:
        fator = total_previsto / total_ideal
        df_base_real = df_escala_ideal.copy()
        df_base_real["Operadores"] = np.maximum(0, np.round(df_base_real["Operadores"] * fator)).astype(int)
        diff = total_previsto - int(df_base_real["Operadores"].sum())
        if diff != 0:
            idx_max = df_base_real["Operadores"].idxmax()
            df_base_real.loc[idx_max, "Operadores"] = max(0, df_base_real.loc[idx_max, "Operadores"] + diff)
        df_base_real["Dur_Num"] = df_base_real["Duração"].str.replace("h", "").astype(int)
        df_base_real["Horas Totais"] = df_base_real["Operadores"] * df_base_real["Dur_Num"]
    else:
        df_base_real = pd.DataFrame(columns=["Entrada", "Duração", "Operadores", "Horas Totais", "Dur_Num"])

    escalados = np.zeros(48)
    for _, row in df_base_real.iterrows():
        h_str = str(row["Entrada"]).split(":")
        ini = int(h_str[0]) * 2 + (1 if int(h_str[1]) >= 30 else 0)
        dur_slots = int(row["Dur_Num"]) * 2
        fim = min(48, ini + dur_slots)
        escalados[ini:fim] += int(row["Operadores"])

    df_escala = df_base_real.drop(columns=["Dur_Num"], errors="ignore")

# --- RESULTADOS PROJETADOS COM A ESCALA ESCOLHIDA ---
agentes_liq_escalados = escalados * (1.0 - shrinkage)
ns_obtido = np.array([delay_q(e, n, espera_alvo, t) for e, n, t in zip(erlangs, agentes_liq_escalados, tmas)])
tme_obtido = np.array([asa(e, n, t) if v > 0 else 0.0 for e, n, t, v in zip(erlangs, agentes_liq_escalados, tmas, volumes)])
ocupacao = np.where(escalados > 0, (volumes * tmas) / (escalados * intervalo_seg), 0.0)

# --- KPIS PRINCIPAIS (EM CARTÕES) ---
total_op = int(df_escala["Operadores"].sum()) if not df_escala.empty else 0
pico_pas = int(np.max(escalados))
ns_ponderado = np.sum(volumes * ns_obtido) / np.sum(volumes) if np.sum(volumes) > 0 else 1.0
tme_ponderado = np.sum(volumes * tme_obtido) / np.sum(volumes) if np.sum(volumes) > 0 else 0.0
prod_media = np.sum(volumes * tmas) / (df_escala["Horas Totais"].sum() * 3600) if total_op > 0 else 0.0

col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Total Operadores (HC)", f"{total_op}", border=True)
col2.metric("Pico de PAs Simultâneas", f"{pico_pas}", border=True)
col3.metric("NS Projetado", f"{ns_ponderado:.2%}", delta=f"{(ns_ponderado - ns_alvo):.2%}", border=True)
col4.metric("TME Projetado", f"{tme_ponderado:.1f} s", border=True)
col5.metric("Ocupação / Prod.", f"{prod_media:.2%}", border=True)

st.divider()

# --- ABAS DO SISTEMA ---
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📈 Gráficos (Operadores & Tráfego)",
    "🗓️ Escala de Turnos",
    "☕ Pausas & Atendentes (NR-17)",
    "📋 Dimensionamento (48 Intervalos)",
    "📡 Raio-X Realizado (DAC)"
])

with tab1:
    fig_op = go.Figure()
    fig_op.add_trace(go.Bar(
        x=horarios,
        y=np.ceil(nec_bruta),
        name="Necessidade (c/ Shrinkage)",
        marker_color="#EF553B"
    ))
    fig_op.add_trace(go.Bar(
        x=horarios,
        y=escalados,
        name="Dimensionado (Escala)",
        marker_color="#636EFA"
    ))
    fig_op.update_layout(
        title="Curva de Operadores: Necessário vs. Dimensionado",
        xaxis_title="Intervalo",
        yaxis_title="Agentes",
        barmode="group",
        hovermode="x unified",
        height=420
    )
    st.plotly_chart(fig_op, use_container_width=True)

    st.divider()

    fig_vol = go.Figure()
    fig_vol.add_trace(go.Bar(
        x=horarios,
        y=volumes,
        name="Volume Projetado",
        marker_color="#00CC96"
    ))
    fig_vol.update_layout(
        title="Volume de Ligações por Intervalo",
        xaxis_title="Intervalo",
        yaxis_title="Chamadas",
        hovermode="x unified",
        height=400
    )
    st.plotly_chart(fig_vol, use_container_width=True)

    fig_ns = go.Figure()
    fig_ns.add_trace(go.Bar(
        x=horarios,
        y=np.round(ns_obtido * 100, 2),
        name="NS Projetado (%)",
        marker_color="#AB63FA"
    ))
    fig_ns.update_layout(
        title="Nível de Serviço Projetado (%) por Intervalo",
        xaxis_title="Intervalo",
        yaxis_title="NS (%)",
        yaxis=dict(range=[0, 105]),
        hovermode="x unified",
        height=400
    )
    st.plotly_chart(fig_ns, use_container_width=True)

with tab2:
    if modo_escala == "Otimizar Escala (Ideal)":
        st.subheader("Grade de Turnos Sugerida pelo Otimizador")
    elif modo_escala == "Digitar Escala Manual":
        st.subheader(f"Grade de Turnos Manual ({total_op} Agentes)")
    else:
        st.subheader(f"Grade de Turnos Projetada para {total_op} Agentes Previstos")

    if not df_escala.empty:
        st.dataframe(df_escala, use_container_width=True, hide_index=True)
    else:
        st.warning("Nenhum turno encontrado para as regras selecionadas. Amplie a janela de entrada ou durações na barra lateral.")

with tab3:
    st.subheader("☕ Sugestão de Pausas NR-17 (Distribuição a cada 10 min)")
    st.caption(
        "Regras aplicadas: 2 pausas de 10 min + 1 lanche de 20 min (entre as pausas de 10), "
        "iniciando 1h após a entrada e terminando 1h antes da saída."
    )

    df_pausas, df_pausas_10m, df_nominal = gerar_pausas_nr17(df_escala, escalados, nec_liquida)
    if not df_pausas.empty:
        st.markdown("#### 1. Resumo por Turno (10 em 10 min)")
        st.dataframe(df_pausas, use_container_width=True, hide_index=True)

        fig_pausas = go.Figure()
        fig_pausas.add_trace(go.Bar(
            x=df_pausas_10m["Horário"],
            y=df_pausas_10m["Pausa 1 (10m)"],
            name="Pausa 1 (10 min)",
            marker_color="#00CC96"
        ))
        fig_pausas.add_trace(go.Bar(
            x=df_pausas_10m["Horário"],
            y=df_pausas_10m["Lanche (20m)"],
            name="Lanche (20 min)",
            marker_color="#FFA15A"
        ))
        fig_pausas.add_trace(go.Bar(
            x=df_pausas_10m["Horário"],
            y=df_pausas_10m["Pausa 2 (10m)"],
            name="Pausa 2 (10 min)",
            marker_color="#636EFA"
        ))
        fig_pausas.update_layout(
            title="Total de Atendentes em Pausa por Intervalo (10 em 10 min)",
            xaxis_title="Horário",
            yaxis_title="Atendentes em Pausa",
            barmode="stack",
            hovermode="x unified",
            height=400
        )
        st.plotly_chart(fig_pausas, use_container_width=True)

        st.divider()

        st.markdown("#### 2. Escala Nominal de Pausas (Clique para digitar o nome de cada atendente)")
        st.caption("Dê um clique duplo na coluna **Atendente** (ou nos horários) para editar diretamente na tela e depois baixe o arquivo pronto.")

        turnos_disp = ["Todos os turnos"] + sorted(df_nominal["Turno"].unique().tolist())
        filtro_turno = st.selectbox("Filtrar por turno:", turnos_disp)

        if filtro_turno != "Todos os turnos":
            df_exibir = df_nominal[df_nominal["Turno"] == filtro_turno].reset_index(drop=True)
        else:
            df_exibir = df_nominal

        df_nominal_editado = st.data_editor(
            df_exibir,
            use_container_width=True,
            hide_index=True,
            num_rows="fixed",
            key="editor_pausas_nominal"
        )

        c_dl1, c_dl2, c_dl3 = st.columns(3)
        with c_dl1:
            csv_nom = df_nominal_editado.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "⬇️ Baixar Escala Nominal (CSV)",
                data=csv_nom,
                file_name="escala_nominal_pausas.csv",
                mime="text/csv"
            )
        with c_dl2:
            csv_pausas = df_pausas.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "⬇️ Baixar Resumo por Turno (CSV)",
                data=csv_pausas,
                file_name="sugestao_pausas_por_turno_10m.csv",
                mime="text/csv"
            )
        with c_dl3:
            csv_10m = df_pausas_10m.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "⬇️ Baixar Consolidado 10 em 10m (CSV)",
                data=csv_10m,
                file_name="pausas_consolidado_10m.csv",
                mime="text/csv"
            )
    else:
        st.info("Nenhuma escala disponível para gerar pausas.")

with tab4:
    df_detalhe = pd.DataFrame({
        "Horário": horarios,
        "Curva (%)": np.round(pesos * 100, 2),
        "Volume Proj.": np.round(volumes, 1),
        "TMA (s)": np.round(tmas, 1),
        "Erlangs": np.round(erlangs, 2),
        "Nec. Líquida": nec_liquida,
        "Nec. Bruta": np.round(nec_bruta, 2),
        "Dimensionado": escalados.astype(int),
        "Diferença": np.round(escalados - nec_bruta, 2),
        "NS Proj. (%)": np.round(ns_obtido * 100, 2),
        "TME Proj. (s)": np.round(tme_obtido, 1),
        "Ocupação (%)": np.round(ocupacao * 100, 1)
    })
    st.dataframe(df_detalhe, use_container_width=True, hide_index=True)
    csv = df_detalhe.to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ Baixar Tabela de Dimensionamento (CSV)", data=csv, file_name="dimensionamento_wfm.csv", mime="text/csv")

with tab5:
    if df_op is not None:
        st.subheader("Indicadores Históricos Extraídos do Arquivo Importado")
        k1, k2, k3, k4 = st.columns(4)
        tot_rec = int(df_op["Recebidas_Total"].sum())
        tot_fora = int(df_op["Fora_Horario"].sum())
        tot_atend = int(df_op["Atendidas"].sum())
        tot_aband = int(df_op["Abandonadas"].sum())
        taxa_aband = (tot_aband / (tot_atend + tot_aband) * 100) if (tot_atend + tot_aband) > 0 else 0

        k1.metric("Total Recebidas (Bruto)", f"{tot_rec:,}", border=True)
        k2.metric("Fora de Horário (Descartadas)", f"{tot_fora:,}", border=True)
        k3.metric("Total Atendidas", f"{tot_atend:,}", border=True)
        k4.metric("Abandonadas / Taxa", f"{tot_aband:,} ({taxa_aband:.1f}%)", border=True)

        df_raiox = df_op[df_op["Recebidas_Total"] > 0][[
            "Horário", "Recebidas_Total", "Fora_Horario", "Volume_Util",
            "Atendidas", "Abandonadas", "TMA_Seg", "TME_Real_Seg", "NS_Real_Pct"
        ]].copy()
        df_raiox.columns = [
            "Horário", "Recebidas", "Fora Horário", "Volume Útil",
            "Atendidas", "Abandonadas", "TMA Real (s)", "TME Real (s)", "NS Tempo 1 (%)"
        ]
        st.dataframe(df_raiox, use_container_width=True, hide_index=True)
    else:
        st.info("Suba o arquivo `frcst.xls` na barra lateral para visualizar o Raio-X histórico da operação.")
