# Robô Ipsemg

Checa o Agendamento Online do Ipsemg (buscas configuradas em `BUSCAS` no `robo.py`):
- Cirurgia odontológica — Gerência Odontológica BH (qualquer profissional)
- Dermatologia — Dra. Viviani Maria Viana Gerken Figueiredo — CEM BH
- Endocrinologia — CEM BH (qualquer profissional)



## Secrets (Settings → Secrets and variables → Actions)

| Nome | O que é |
|---|---|
| `IPSEMG_MATRICULA` | Matrícula (sem o DV) |
| `IPSEMG_DV` | Dígito verificador |
| `IPSEMG_SENHA` | Senha do Agendamento Online |
| `TELEGRAM_BOT_TOKEN` | Token do bot criado no @BotFather |
| `TELEGRAM_CHAT_ID` | Opcional — o robô descobre sozinho se você mandou "oi" para o bot |

## Mudar a busca

Edite a lista `BUSCAS` no topo do `robo.py`.

## Parar o robô

Actions → Robo Ipsemg → ⋯ → Disable workflow.

## Quando roda

Repositório público (Actions grátis). O GitHub dispara a cada 15 min:

- Sem consulta marcada (em alguma busca): busca toda vez, marca a 1ª vaga e avisa no Telegram.
- Com consulta marcada em todas as buscas: só confere de 6 em 6 h se elas continuam lá
  (`decidir.py`); se alguma sumir, volta aos 15 min.

Prints e logs detalhados não são salvos no repositório (é público).
