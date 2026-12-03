"""
Decide se esta execução roda o robô. Imprime 'rodar=sim' ou 'rodar=nao'.
- Execução manual/push: sempre roda.
- Chamada do cron (a cada 45 min): se TODAS as buscas já têm consulta marcada,
  só roda se a última busca bem-sucedida foi há 6 h ou mais.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRT = timezone(timedelta(hours=-3))
INTERVALO_LENTO = timedelta(hours=6) - timedelta(minutes=10)  # folga p/ atrasos do cron

def decidir():
    if os.environ.get("ORIGEM") != "cron":
        return True, "execução manual/push"
    try:
        estado = json.loads((Path(__file__).parent / "estado.json").read_text(encoding="utf-8"))
    except Exception:
        return True, "sem estado.json"
    if not estado.get("consulta_agendada"):
        return True, "sem consulta marcada — modo 45 min"
    try:
        ultima = datetime.strptime(estado["ultima_busca_ok"], "%d/%m/%Y %H:%M").replace(tzinfo=BRT)
    except Exception:
        return True, "sem data da última busca"
    passou = datetime.now(BRT) - ultima
    if passou >= INTERVALO_LENTO:
        return True, f"consulta marcada; última conferência há {passou} — conferindo"
    return False, f"consulta marcada; última conferência há {passou} (< 6 h) — pulando"

rodar, motivo = decidir()
print(motivo, file=sys.stderr)
print(f"rodar={'sim' if rodar else 'nao'}")
