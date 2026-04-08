# Passo a passo de teste — PID Tuner Pro v9

## 1. Abrir o app
- Abra o link do Streamlit.
- Aguarde a tela principal carregar.

## 2. Carregar o arquivo
- Clique em **Carregue um CSV ou Excel**.
- Selecione o histórico da malha.
- Confira se a prévia da tabela apareceu.

## 3. Mapear as colunas
- Em **Tempo**, escolha a coluna de timestamp.
- Em **PV**, escolha a variável de processo.
- Em **SP**, escolha o setpoint.
- Em **MV / OUT**, escolha a saída do controlador.

## 4. Usar a pré-visualização
- Veja o gráfico bruto com **PV**, **SP** e **MV/OUT**.
- Use esse gráfico para localizar startup, lavagem, quebra, troca de grade ou picos ruins.

## 5. Excluir trechos manualmente
- Em **Janela para excluir visualmente**, ajuste o intervalo ruim.
- Clique em **Adicionar janela de exclusão**.
- Repita quantas vezes quiser.
- Se precisar, clique em **Remover última janela** ou **Limpar janelas**.

## 6. Preencher metadados
- Cliente
- Planta
- Nome da malha
- Tag
- Tipo de malha

## 7. Configurar a análise robusta
Sugestão inicial:
- **Método de outliers**: Auto
- **Reamostragem**: 60s
- **Aplicar filtro em**: PV e MV
- **Tratamento**: Interpolar
- **Intensidade**: 1.6
- **Número de passadas**: 2 ou 3
- **Modelo usado para sintonia**: Auto
- **Métodos de sintonia**: Comparar todos

## 8. Rodar a análise
- Clique em **Rodar análise**.
- Verifique a nota, a classificação, o método de outlier escolhido e o modelo-base.

## 9. Conferir a qualidade do dado
- Abra a aba **Qualidade do dado**.
- Veja o gráfico de dados brutos, limpos e pontos sinalizados.
- Veja a tabela comparando os métodos de outlier.

## 10. Conferir a modelagem
- Abra a aba **Modelagem**.
- Compare **PV real x PV prevista** para cada modelo.
- Veja RMSE, FIT e R².
- Confirme qual modelo foi usado como base para sintonia.

## 11. Conferir as sintonias
- Abra a aba **Sintonia e simulação**.
- Veja a tabela com **Kc**, **Ti (s)**, **Ki (1/s)** e **Td (s)**.
- Compare o comportamento previsto da PV.
- Compare também MV prevista e erro previsto.

## 12. Testar sintonia manual
- Em **Teste manual de sintonia**, digite **Kc**, **Ti** e **Td**.
- Clique em **Adicionar/atualizar teste manual**.
- Marque essa curva na comparação.

## 13. Comparar com o PID atual
- Marque **Incluir PID atual na comparação**.
- Digite os valores atuais da planta.
- Compare a curva atual com as propostas e com o teste manual.

## 14. Gerar relatório
- Abra a aba **Relatório**.
- Clique em **Gerar relatório desta malha**.
- Depois clique em **Baixar relatório Word**.

## 15. Quando usar exclusão manual antes da análise robusta
Use a exclusão manual quando houver:
- startup
- shutdown
- quebra de folha
- troca de grade
- lavagem
- instrumento evidentemente fora de leitura
- períodos que claramente não representam a malha em regime normal

## 16. Ordem prática recomendada em campo
1. Pré-visualizar
2. Excluir janelas ruins
3. Rodar análise robusta
4. Validar PV real x PV prevista
5. Começar pelo **IMC/SIMC robusto**
6. Comparar com o PID atual
7. Fazer um teste manual fino, se necessário
