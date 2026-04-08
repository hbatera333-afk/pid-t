# PID Tuner Pro v10

Versão de campo focada em diagnóstico de malhas, modelagem, apoio à sintonia e apresentação clara para cliente.

## Novidades da v10
- Seleção de janelas de exclusão por **mouse**, **slider** ou **data/hora exata**.
- Cinco métodos de outlier com controle de intensidade, passadas e estratégia de limpeza.
- Comparação de modelos: **FOPDT, SOPDT, ARX(2,2), ARX(3,3) e ARX(4,4)**.
- Comparação de **6 candidatos de sintonia**: IMC/SIMC robusto, IMC/SIMC recomendado, Ziegler-Nichols, Cohen-Coon, CHR 0% overshoot e CHR 20% overshoot.
- Gráficos mais claros em unidades reais: **PV prevista**, **MV prevista** e **erro previsto**.
- Tabela com explicações acessíveis para RMSE, FIT, R², IAE, ISE, ITAE, overshoot e esforço da MV.
- Teste manual de **Kc, Ti e Td** incluído na comparação.
- Relatório Word para uma malha ou para um portfólio de malhas.

## Execução local
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Fluxo recomendado
1. Carregue o histórico.
2. Mapeie Tempo, PV, SP e MV.
3. Faça os recortes manuais, se necessário.
4. Rode a análise robusta.
5. Compare os modelos.
6. Compare as sintonias e teste ajustes manuais.
7. Gere o relatório Word.
