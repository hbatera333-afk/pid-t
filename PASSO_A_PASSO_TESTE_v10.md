# Passo a passo de teste — PID Tuner Pro v10

## 1. Abrir o software
No Prompt de Comando:

```bat
cd C:\PID_TUNER\pid_tuner_python_field_diagnostics_v10\pid_tuner_field_pro_v10
.venv\Scripts\activate.bat
python -m streamlit run app.py
```

## 2. Carregar um arquivo
- Clique em **Carregue um CSV ou Excel**
- Use um histórico com **Tempo, PV, SP e MV/OUT**

## 3. Mapear as colunas
- Tempo
- PV
- SP
- MV / OUT

## 4. Excluir trechos ruins antes da análise
Você pode fazer isso de 3 formas:
- **Pelo mouse**: faça box-select no gráfico e clique em **Criar janela a partir da seleção**
- **Pelo slider**: ajuste início e fim
- **Digitando início e fim**: informe data/hora/min/seg ou valores numéricos

## 5. Configurar a análise
Sugestão inicial para campo:
- Método de outliers: **Auto**
- Reamostragem: **60s**
- Aplicar filtro em: **PV e MV**
- Tratamento: **Interpolar**
- Intensidade: **1.8**
- Passadas: **3**
- Modelo para sintonia: **Auto**
- Métodos de sintonia: **Comparar todos**

## 6. Rodar a análise
Clique em **Rodar análise**.

## 7. Ler o resultado
### Resumo executivo
Veja:
- nota da malha
- classificação
- principais razões da nota
- leitura simples de cada indicador

### Qualidade do dado
Veja:
- gráfico de PV bruta x PV limpa
- método de outlier escolhido
- quanto foi sinalizado/removido

### Modelagem
Veja:
- comparação entre modelos
- gráfico **PV real x PV prevista**
- modelo equivalente usado na sintonia

### Sintonia e simulação
Veja:
- tabela com os candidatos de sintonia
- teste manual de Kc, Ti e Td
- gráfico da **resposta prevista da PV em unidades reais**
- gráfico do **esforço da MV**
- gráfico do **erro previsto**
- ranking prático das sintonias

## 8. Gerar relatório
Na aba **Relatório**:
- clique em **Gerar relatório desta malha**
- ou **Gerar relatório do portfólio**
- depois clique em **Baixar relatório Word**

## 9. Fluxo sugerido para usar com cliente
1. mostrar o histórico bruto
2. explicar o recorte manual dos trechos ruins
3. mostrar por que o método de outlier escolhido foi o melhor
4. mostrar PV real x PV prevista
5. mostrar o modelo equivalente usado na sintonia
6. comparar as sintonias pela curva da PV
7. discutir esforço da MV e erro previsto
8. fechar com o ranking prático das sintonias
