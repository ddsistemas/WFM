import math
import numpy as np
import pandas as pd
from scipy.optimize import milp, LinearConstraint, Bounds


def erlang_c_prob(A: float, N: int) -> float:
    """Calcula a probabilidade de espera (Erlang C) sem risco de overflow."""
    if N <= A:
        return 1.0
    inv_b = 1.0
    for k in range(1, N + 1):
        inv_b = 1.0 + (k / A) * inv_b
    b = 1.0 / inv_b
    return b / (1.0 - (A / N) * (1.0 - b))


def delay_q(A: float, N: float, T: float, AHT: float) -> float:
    """Nível de Serviço Erlang C (0 a 1)."""
    if A <= 0:
        return 1.0
    if N <= A or AHT <= 0:
        return 0.0

    n_int = int(math.floor(N))
    frac = N - n_int

    if frac > 0 and n_int > A:
        sl1 = 1.0 - erlang_c_prob(A, n_int) * math.exp(-(n_int - A) * (T / AHT))
        sl2 = 1.0 - erlang_c_prob(A, n_int + 1) * math.exp(-(n_int + 1 - A) * (T / AHT))
        return sl1 + frac * (sl2 - sl1)
    elif n_int <= A:
        sl2 = 1.0 - erlang_c_prob(A, n_int + 1) * math.exp(-(n_int + 1 - A) * (T / AHT))
        return frac * sl2
    return 1.0 - erlang_c_prob(A, n_int) * math.exp(-(n_int - A) * (T / AHT))


def asa(A: float, N: float, AHT: float) -> float:
    """Tempo Médio de Espera - TME Erlang C (segundos)."""
    if A <= 0:
        return 0.0
    if N <= A:
        return 999999.0

    n_int = int(math.floor(N))
    frac = N - n_int

    if frac > 0 and n_int > A:
        asa1 = (erlang_c_prob(A, n_int) * AHT) / (n_int - A)
        asa2 = (erlang_c_prob(A, n_int + 1) * AHT) / (n_int + 1 - A)
        return asa1 + frac * (asa2 - asa1)
    return (erlang_c_prob(A, n_int) * AHT) / (n_int - A)


def agents_required(A: float, SL_target: float, T: float, AHT: float) -> int:
    """Agentes líquidos necessários para atingir o Nível de Serviço alvo."""
    if A <= 0 or AHT <= 0:
        return 0
    n = max(1, int(math.floor(A)) + 1)
    while delay_q(A, float(n), T, AHT) < SL_target:
        n += 1
        if n > 5000:
            break
    return n


def calcular_shrinkage(lanche_min=20, banheiro_min=10, descanso_min=10,
                       ginastica_min=0, to_min=0, vago_min=0, jornada_min=300) -> float:
    """Calcula o percentual total de improdutividade/pausas."""
    total_pausas = lanche_min + banheiro_min + descanso_min + ginastica_min + to_min + vago_min
    return min(0.95, max(0.0, total_pausas / jornada_min))


def otimizar_turnos(necessidade_bruta: np.ndarray,
                    entradas_permitidas: list[int],
                    duracoes_horas: list[int]) -> tuple[pd.DataFrame, np.ndarray]:
    """Otimiza a escala de turnos via Programação Linear Inteira Mista (MILP)."""
    n_intervalos = 48
    turnos_candidatos = []

    for dur_h in duracoes_horas:
        slots = dur_h * 2
        for inicio in entradas_permitidas:
            if inicio + slots <= n_intervalos:
                vetor_cobertura = np.zeros(n_intervalos)
                vetor_cobertura[inicio:inicio + slots] = 1
                hora_str = f"{inicio // 2:02d}:{(inicio % 2) * 30:02d}"
                turnos_candidatos.append({
                    "Turno": f"{dur_h}h",
                    "Entrada": hora_str,
                    "Inicio_Idx": inicio,
                    "Duracao_H": dur_h,
                    "Cobertura": vetor_cobertura
                })

    if not turnos_candidatos:
        return pd.DataFrame(), np.zeros(n_intervalos)

    A_mat = np.column_stack([t["Cobertura"] for t in turnos_candidatos])
    c = np.array([t["Duracao_H"] for t in turnos_candidatos], dtype=float)
    b_lower = np.ceil(necessidade_bruta)
    b_upper = np.full(n_intervalos, np.inf)

    constraints = LinearConstraint(A_mat, b_lower, b_upper)
    integrality = np.ones(len(turnos_candidatos))
    bounds = Bounds(0, np.inf)

    res = milp(c=c, integrality=integrality, bounds=bounds, constraints=constraints)
    x_opt = np.round(res.x).astype(int) if res.success else np.zeros(len(turnos_candidatos), dtype=int)
    escalados_intervalo = A_mat @ x_opt

    df_escala = pd.DataFrame([
        {
            "Entrada": t["Entrada"],
            "Duração": t["Turno"],
            "Operadores": int(qtd),
            "Horas Totais": int(qtd * t["Duracao_H"])
        }
        for t, qtd in zip(turnos_candidatos, x_opt) if qtd > 0
    ])

    return df_escala, escalados_intervalo


def processar_arquivo_operacao(arquivo, incluir_acw_hold: bool = True,
                               descontar_fora_horario: bool = True) -> pd.DataFrame:
    """
    Lê o relatório bruto do DAC (frcst.xls) ou planilhas tabulares (.xlsx/.xls)
    e retorna os dados consolidados nos 48 intervalos de 30 minutos.
    """
    xl = pd.ExcelFile(arquivo)
    horarios_48 = [f"{i // 2:02d}:{(i % 2) * 30:02d}" for i in range(48)]

    df_base = pd.DataFrame({
        "Horário": horarios_48,
        "Recebidas_Total": np.zeros(48),
        "Fora_Horario": np.zeros(48),
        "Volume_Util": np.zeros(48),
        "Atendidas": np.zeros(48),
        "Abandonadas": np.zeros(48),
        "TMA_Seg": np.zeros(48),
        "TME_Real_Seg": np.zeros(48),
        "NS_Real_Pct": np.zeros(48),
        "Peso_Volume": np.zeros(48)
    })

    # Verifica se é o formato DAC (frcst.xls) pela presença das colunas padrão
    df_raw = pd.read_excel(xl, sheet_name=0)
    colunas = [str(c).strip() for c in df_raw.columns]

    if "Total de chamadas recebidas" in colunas:
        for _, row in df_raw.iterrows():
            hora_str = str(row.get("Horário", "")).strip()
            if " " in hora_str:
                hora_str = hora_str.split(" ")[-1]
            partes = hora_str.split(":")
            if len(partes) >= 2 and partes[0].isdigit():
                idx = int(partes[0]) * 2 + (1 if int(partes[1]) >= 30 else 0)
                if 0 <= idx < 48:
                    rec = float(pd.to_numeric(row.get("Total de chamadas recebidas", 0), errors="coerce") or 0)
                    fora = float(pd.to_numeric(row.get("Total de chamadas recebidas fora de horário", 0), errors="coerce") or 0)
                    atend = float(pd.to_numeric(row.get("Total de chamadas recebidas atendidas", 0), errors="coerce") or 0)
                    aband = float(pd.to_numeric(row.get("Total de chamadas recebidas abandonadas", 0), errors="coerce") or 0)

                    t_conv = float(pd.to_numeric(row.get("Tempo de conversação nas chamadas recebidas", 0), errors="coerce") or 0)
                    t_acw = float(pd.to_numeric(row.get("Tempo total de pós-atendimento das chamadas recebidas", 0), errors="coerce") or 0)
                    t_hold = float(pd.to_numeric(row.get("Tempo total de hold/retenção das chamadas recebidas", 0), errors="coerce") or 0)
                    t_fila = float(pd.to_numeric(row.get("Tempo total das chamadas que entraram na fila e foram atendidas", 0), errors="coerce") or 0)
                    ns1 = float(pd.to_numeric(row.get("Atendidas no tempo 1 (NS)", 0), errors="coerce") or 0)

                    vol_util = max(0.0, rec - fora) if descontar_fora_horario else rec
                    tempo_total_atend = (t_conv + t_acw + t_hold) if incluir_acw_hold else t_conv

                    df_base.loc[idx, "Recebidas_Total"] = rec
                    df_base.loc[idx, "Fora_Horario"] = fora
                    df_base.loc[idx, "Volume_Util"] = vol_util
                    df_base.loc[idx, "Atendidas"] = atend
                    df_base.loc[idx, "Abandonadas"] = aband
                    df_base.loc[idx, "TMA_Seg"] = (tempo_total_atend / atend) if atend > 0 else 0.0
                    df_base.loc[idx, "TME_Real_Seg"] = (t_fila / atend) if atend > 0 else 0.0
                    df_base.loc[idx, "NS_Real_Pct"] = (ns1 / atend * 100.0) if atend > 0 else 0.0

    else:
        # Compatibilidade com o modelo tabular simples (Col A=Hora, Col B=Vol, Col E=TMA seg)
        for _, row in df_raw.iterrows():
            hora_str = str(row.iloc[0]).strip()
            if " " in hora_str:
                hora_str = hora_str.split(" ")[-1]
            partes = hora_str.split(":")
            if len(partes) >= 2 and partes[0].isdigit():
                idx = int(partes[0]) * 2 + (1 if int(partes[1]) >= 30 else 0)
                if 0 <= idx < 48:
                    vol = float(pd.to_numeric(row.iloc[1], errors="coerce") or 0)
                    tma = float(pd.to_numeric(str(row.iloc[4]).replace(",", "."), errors="coerce") or 0) if len(row) > 4 else 0.0
                    df_base.loc[idx, "Recebidas_Total"] = vol
                    df_base.loc[idx, "Volume_Util"] = vol
                    df_base.loc[idx, "Atendidas"] = vol
                    df_base.loc[idx, "TMA_Seg"] = tma

    total_vol = df_base["Volume_Util"].sum()
    if total_vol > 0:
        df_base["Peso_Volume"] = df_base["Volume_Util"] / total_vol

    return df_base

def gerar_pausas_nr17(df_escala: pd.DataFrame,
                      escalados: np.ndarray,
                      nec_liquida: np.ndarray):
    """
    Gera sugestão de pausas NR-17 em intervalos de 10 minutos (144 slots/dia):
    - Pausa 1: 10 min (1 slot)
    - Lanche: 20 min (2 slots consecutivos, entre P1 e P2)
    - Pausa 2: 10 min (1 slot)
    - Janela: 1h após entrada até 1h antes da saída.
    Retorna: (df_por_turno, df_intervalos_10m, df_nominal)
    """
    if df_escala.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    folga_30 = (escalados - nec_liquida).astype(float)
    folga_10 = np.repeat(folga_30, 3).copy()

    p1_total = np.zeros(144, dtype=int)
    lanche_total = np.zeros(144, dtype=int)
    p2_total = np.zeros(144, dtype=int)

    def idx10_para_hora(idx: int) -> str:
        total_min = idx * 10
        return f"{total_min // 60:02d}:{total_min % 60:02d}"

    registros_turno = []
    registros_nominais = []
    contador_op = 1

    for _, row in df_escala.iterrows():
        entrada_str = str(row["Entrada"])
        h_str = entrada_str.split(":")
        ini_30 = int(h_str[0]) * 2 + (1 if int(h_str[1]) >= 30 else 0)
        ini_10 = ini_30 * 3

        dur_h = int(str(row["Duração"]).replace("h", ""))
        qtd_ops = int(row["Operadores"])
        if qtd_ops <= 0:
            continue

        fim_10 = min(144, ini_10 + dur_h * 6)
        saida_str = idx10_para_hora(fim_10)

        j_ini = ini_10 + 6
        j_fim = fim_10 - 6

        if j_fim - j_ini < 6:
            p1_slots = [max(ini_10, j_ini)]
            l_slots = [min(142, p1_slots[0] + 1)]
            p2_slots = [min(143, l_slots[0] + 2)]
        else:
            tamanho = j_fim - j_ini
            corte1 = j_ini + max(1, tamanho // 3)
            corte2 = j_ini + max(3, (2 * tamanho) // 3)

            p1_slots = list(range(j_ini, corte1))
            l_slots = list(range(corte1, max(corte1 + 1, corte2 - 1)))
            p2_slots = list(range(corte2, j_fim))

        contagem_p1 = {}
        contagem_l = {}
        contagem_p2 = {}

        for _ in range(qtd_ops):
            # Pausa 1 (10 min = 1 slot)
            s1 = max(p1_slots, key=lambda s: folga_10[s])
            folga_10[s1] -= 1.0
            p1_total[s1] += 1
            contagem_p1[s1] = contagem_p1.get(s1, 0) + 1

            # Lanche (20 min = 2 slots consecutivos sL e sL+1)
            sL = max(l_slots, key=lambda s: min(folga_10[s], folga_10[s + 1]))
            folga_10[sL] -= 1.0
            folga_10[sL + 1] -= 1.0
            lanche_total[sL] += 1
            lanche_total[sL + 1] += 1
            contagem_l[sL] = contagem_l.get(sL, 0) + 1

            # Pausa 2 (10 min = 1 slot)
            s2 = max(p2_slots, key=lambda s: folga_10[s])
            folga_10[s2] -= 1.0
            p2_total[s2] += 1
            contagem_p2[s2] = contagem_p2.get(s2, 0) + 1

            # Linha individual para preenchimento do nome do atendente
            registros_nominais.append({
                "Atendente": f"Operador {contador_op:02d}",
                "Turno": f"{entrada_str} às {saida_str} ({dur_h}h)",
                "Pausa 1 (10 min)": f"{idx10_para_hora(s1)} - {idx10_para_hora(s1 + 1)}",
                "Lanche (20 min)": f"{idx10_para_hora(sL)} - {idx10_para_hora(sL + 2)}",
                "Pausa 2 (10 min)": f"{idx10_para_hora(s2)} - {idx10_para_hora(s2 + 1)}"
            })
            contador_op += 1

        def formatar_alocacao(mapa_slots: dict) -> str:
            itens = sorted(mapa_slots.items(), key=lambda x: x[0])
            return " | ".join([f"{idx10_para_hora(s)} ({q} op.)" for s, q in itens])

        registros_turno.append({
            "Turno": f"{entrada_str} ({dur_h}h)",
            "Operadores": qtd_ops,
            "Janela NR-17": f"{idx10_para_hora(j_ini)} às {idx10_para_hora(j_fim)}",
            "Pausa 1 (10 min)": formatar_alocacao(contagem_p1),
            "Lanche (20 min)": formatar_alocacao(contagem_l),
            "Pausa 2 (10 min)": formatar_alocacao(contagem_p2)
        })

    df_por_turno = pd.DataFrame(registros_turno)

    total_em_pausa = p1_total + lanche_total + p2_total
    df_10m = pd.DataFrame({
        "Horário": [idx10_para_hora(i) for i in range(144)],
        "Pausa 1 (10m)": p1_total,
        "Lanche (20m)": lanche_total,
        "Pausa 2 (10m)": p2_total,
        "Total em Pausa": total_em_pausa
    })
    df_10m = df_10m[df_10m["Total em Pausa"] > 0].reset_index(drop=True)

    df_nominal = pd.DataFrame(registros_nominais)
    # Ordena nominalmente por horário de entrada e Pausa 1
    if not df_nominal.empty:
        df_nominal = df_nominal.sort_values(by=["Turno", "Pausa 1 (10 min)", "Lanche (20 min)"]).reset_index(drop=True)

    return df_por_turno, df_10m, df_nominal