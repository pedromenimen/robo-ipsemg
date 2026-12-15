"""
Robô Ipsemg — procura vagas (odontologia e médicas) no Agendamento Online
e avisa pelo Telegram quando aparecer vaga nova.

Variáveis de ambiente (cadastradas como Secrets no GitHub):
  IPSEMG_MATRICULA, IPSEMG_DV, IPSEMG_SENHA
  TELEGRAM_BOT_TOKEN
  TELEGRAM_CHAT_ID   (opcional; se faltar, o robô descobre sozinho pela
                      última mensagem que você mandou para o bot)
"""

import html
import re
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# ---------------------------------------------------------------- configuração
BUSCAS = [
    {
        "nome": "Cirurgia odontológica",
        "menu": "Marcar Consulta Odontológica",
        "campos": {
            "Local de Atendimento": "BELO HORIZONTE - GERENCIA ODONTOLOGICA",
            "Especialidade": "CIRURGIA ODONTOLOGICA",
            "Subespecialidade": "CIRURGIA ODONTOLOGICA / ESTOMATOLOGIA",
        },
    },
    {
        "nome": "Dermatologia (Dra. Viviani)",
        "menu": "Marcar Consulta Médica",
        "campos": {
            "Local de Atendimento": "BELO HORIZONTE - CENTRO DE ESPECIALIDADES MEDICAS",
            "Especialidade": "DERMATOLOGIA",
            "Subespecialidade": "DERMATOLOGIA",
            "Profissional": "VIVIANI MARIA VIANA GERKEN FIGUEIREDO",
        },
    },
    {
        "nome": "Endocrinologia",
        "menu": "Marcar Consulta Médica",
        "campos": {
            "Local de Atendimento": "BELO HORIZONTE - CENTRO DE ESPECIALIDADES MEDICAS",
            "Especialidade": "ENDOCRINOLOGIA",
            "Subespecialidade": "ENDOCRINOLOGIA",
        },
    },
]
URL_LOGIN = (
    "http://agendamentoonline.ipsemg.mg.gov.br/giwc-frontend/"
    "br/gov/prodemge/ipsemg/giwc/visao/seguranca/login.zul"
)
URL_SITE = "http://agendamentoonline.ipsemg.mg.gov.br/giwc-frontend/"
CLICOU_MARCAR = False
MARCAR_SOZINHO = True  # marca a 1ª vaga que achar, só se ainda não houver consulta marcada
FALHAS_ANTES_DE_AVISAR = 3  # o site às vezes oscila; só avisa erro depois de 3 falhas seguidas

RAIZ = Path(__file__).parent
ARQ_ESTADO = RAIZ / "estado.json"
PASTA_LOG = RAIZ / "log"
BRT = timezone(timedelta(hours=-3))


def agora():
    return datetime.now(BRT).strftime("%d/%m/%Y %H:%M")


def log(msg):
    print(f"[{agora()}] {msg}", flush=True)


# ---------------------------------------------------------------- estado
def ler_estado():
    try:
        return json.loads(ARQ_ESTADO.read_text(encoding="utf-8"))
    except Exception:
        return {}


def salvar_estado(estado):
    ARQ_ESTADO.write_text(
        json.dumps(estado, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------- telegram
def telegram_chat_id(token, estado):
    cid = os.environ.get("TELEGRAM_CHAT_ID") or estado.get("chat_id")
    if cid:
        return str(cid)
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20)
    r.raise_for_status()
    for upd in reversed(r.json().get("result", [])):
        msg = upd.get("message") or upd.get("edited_message")
        if msg and msg.get("chat", {}).get("type") == "private":
            cid = str(msg["chat"]["id"])
            estado["chat_id"] = cid
            return cid
    raise RuntimeError(
        "Não achei seu chat no Telegram. Mande um 'oi' para o seu bot e rode de novo."
    )


ENVIADAS = 0  # mensagens enviadas nesta rodada


def telegram(texto, estado, silenciosa=False):
    """Envia mensagem; nunca derruba o robô. Retorna True se enviou."""
    global ENVIADAS
    try:
        _telegram(texto, estado, silenciosa)
        ENVIADAS += 1
        return True
    except Exception as e:
        log(f"Falha no Telegram: {e}")
        return False


def _telegram(texto, estado, silenciosa=False):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    cid = telegram_chat_id(token, estado)
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": cid,
            "text": texto,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": silenciosa,
        },
        timeout=20,
    )
    r.raise_for_status()
    log("Mensagem enviada no Telegram.")


def telegram_prints(legenda, estado, silenciosa=False):
    """Manda os prints das telas de busca (tela_*.png) num álbum, com a legenda no 1º.
    Se não houver print ou o envio falhar, manda só o texto. Retorna True se enviou algo."""
    global ENVIADAS
    prints = sorted(PASTA_LOG.glob("tela_*.png"))[:10]
    if prints:
        try:
            token = os.environ["TELEGRAM_BOT_TOKEN"]
            cid = telegram_chat_id(token, estado)
            media, arquivos = [], {}
            for i, arq in enumerate(prints):
                item = {"type": "photo", "media": f"attach://f{i}"}
                if i == 0:
                    item.update(caption=legenda, parse_mode="HTML")
                media.append(item)
                arquivos[f"f{i}"] = (arq.name, arq.read_bytes(), "image/png")
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMediaGroup",
                data={"chat_id": cid, "media": json.dumps(media),
                      "disable_notification": json.dumps(silenciosa)},
                files=arquivos,
                timeout=60,
            )
            r.raise_for_status()
            ENVIADAS += 1
            log(f"Mensagem enviada no Telegram com {len(prints)} print(s).")
            return True
        except Exception as e:
            log(f"Falha ao mandar prints ({e}); mando só o texto.")
    return telegram(legenda, estado, silenciosa)


# ---------------------------------------------------------------- site (ZK)
JS_COMBO_DO_ROTULO = """(rotulo) => {
  const vis = e => e && e.offsetParent !== null;
  const lab = [...document.querySelectorAll('.z-label')]
      .find(e => vis(e) && e.textContent.trim() === rotulo);
  if (!lab) return null;
  const cb = [...document.querySelectorAll('.z-combobox')]
      .filter(vis)
      .find(c => lab.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING);
  return cb ? cb.id : null;
}"""

JS_LINHAS = r"""() => {
  const out = [];
  const lbs = [...document.querySelectorAll('.z-listbox')]
      .filter(l => l.offsetParent !== null && l.innerText.includes('Data/Hora Consulta'));
  for (const lb of lbs) {
    for (const it of lb.querySelectorAll('.z-listitem')) {
      if (it.offsetParent === null) continue;
      const cells = [...it.querySelectorAll('.z-listcell')]
          .map(c => c.innerText.replace(/\s+/g, ' ').trim());
      if (cells.some(c => /\d{2}\/\d{2}\/\d{4}/.test(c))) out.push(cells);
    }
  }
  return out;
}"""


def esperar_zk(page, extra=0.8):
    try:
        page.wait_for_function(
            "() => !(window.zAu && zAu.processing && zAu.processing())", timeout=20000
        )
    except PWTimeout:
        pass
    time.sleep(extra)


def escolher(page, rotulo, texto):
    cid = None
    for _ in range(120):  # até 60 s — o site às vezes demora
        cid = page.evaluate(JS_COMBO_DO_ROTULO, rotulo)
        if cid:
            break
        time.sleep(0.5)
    if not cid:
        raise RuntimeError(f"Campo '{rotulo}' não encontrado na página.")
    page.click(f"#{cid}-btn")
    item = page.locator(f"#{cid}-pp li.z-comboitem",
                        has_text=re.compile(r"^\s*" + r"\s+".join(map(re.escape, texto.split())) + r"\s*$")).first
    try:
        item.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        opcoes = page.locator(f"#{cid}-pp li.z-comboitem").all_inner_texts()
        raise RuntimeError(f"Opção '{texto}' não existe em '{rotulo}'. Opções: {opcoes}")
    item.click()
    esperar_zk(page)
    valor = page.input_value(f"#{cid}-real")
    if " ".join(valor.split()) != " ".join(texto.split()):
        raise RuntimeError(f"'{rotulo}' ficou como '{valor}', esperado '{texto}'.")
    log(f"{rotulo}: {texto}")


JS_OPACIDADE_AVISO = r"""(texto) => {
  // Opacidade real do aviso (toast): a do próprio elemento vezes a de todos os pais
  let alvo = null;
  for (const el of document.querySelectorAll('body *')) {
    if (el.offsetParent === null || !el.innerText || !el.innerText.includes(texto)) continue;
    alvo = el;  // o último que contém o texto é o mais interno
  }
  if (!alvo) return 0;
  let op = 1;
  for (let el = alvo; el && el.nodeType === 1; el = el.parentElement) {
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') return 0;
    op *= parseFloat(st.opacity || '1');
  }
  return op;
}"""


def esperar_aviso_visivel(page, texto, limite=6):
    """Espera o toast terminar a animação de entrada (opacidade ~1) antes do print."""
    fim = time.time() + limite
    melhor = 0
    while time.time() < fim:
        try:
            op = page.evaluate(JS_OPACIDADE_AVISO, texto)
        except Exception:
            op = 0
        if op >= 0.98:
            time.sleep(0.2)  # folga para terminar de pintar
            return
        if op < melhor - 0.05:
            return  # já está sumindo: tira o print agora, antes que desapareça
        melhor = max(melhor, op)
        time.sleep(0.1)


def fazer_busca(page, busca):
    """Abre a tela da busca a partir da página inicial, preenche e pesquisa."""
    page.goto(URL_SITE, wait_until="domcontentloaded", timeout=120000)
    menu = page.locator(f"text={busca['menu']} >> visible=true").first
    menu.wait_for(state="visible", timeout=120000)
    menu.click()
    esperar_zk(page, 1.5)
    for rotulo, texto in busca["campos"].items():
        escolher(page, rotulo, texto)
    page.locator("button:visible", has_text="Pesquisar").first.click()
    log(f"Pesquisando {busca['nome']}…")
    for _ in range(60):
        try:
            linhas = page.evaluate(JS_LINHAS)
            corpo = page.inner_text("body")
        except Exception as e:  # a página recarregou no meio; espera e tenta de novo
            if "context was destroyed" not in str(e) and "navigat" not in str(e):
                raise
            log(f"Página recarregou após Pesquisar ({page.url}); aguardando…")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=30000)
            except PWTimeout:
                pass
            esperar_zk(page, 1)
            continue
        if linhas:
            return linhas
        if "Não há vagas" in corpo:
            esperar_aviso_visivel(page, "Não há vagas")
            return []
        time.sleep(0.5)
    try:
        trecho = " ".join(page.inner_text("body").split())[:600]
    except Exception:
        trecho = "?"
    raise RuntimeError(f"{busca['nome']}: busca terminou sem resultado nem aviso de 'sem vagas'. "
                       f"URL={page.url} Tela: {trecho}")


JS_AGENDADAS = r"""() => {
  const out = [];
  for (const lb of document.querySelectorAll('.z-listbox')) {
    if (lb.offsetParent === null || !lb.innerText.includes('Cancelar ou Confirmar')) continue;
    for (const it of lb.querySelectorAll('.z-listitem')) {
      if (it.offsetParent === null) continue;
      const cells = [...it.querySelectorAll('.z-listcell')]
          .map(c => c.innerText.replace(/\s+/g, ' ').trim());
      if (cells.some(c => /\d{2}\/\d{2}\/\d{4}/.test(c))) out.push(cells);
    }
  }
  return out;
}"""


def consultas_agendadas(page):
    """Abre 'Cancelar ou Confirmar Consulta' e devolve as consultas marcadas."""
    page.goto(URL_SITE, wait_until="domcontentloaded", timeout=120000)
    menu = page.locator("text=Cancelar ou Confirmar Consulta >> visible=true").first
    menu.wait_for(state="visible", timeout=120000)
    menu.click()
    esperar_zk(page, 1.5)
    for _ in range(60):
        linhas = page.evaluate(JS_AGENDADAS)
        if linhas:
            return linhas
        if "Não foi encontrada consulta" in page.inner_text("body"):
            return []
        time.sleep(0.5)
    raise RuntimeError("Tela de consultas agendadas não carregou.")


def marcar(page, vaga):
    """Clica na vaga (já na tela de resultado) e confirma em 'Marcar'. Devolve o texto da resposta."""
    item = page.locator(".z-listbox:visible .z-listitem:visible", has_text=vaga[0]).first
    item.click()
    janela = page.locator(".z-window:visible", has_text="Confirmar Agendamento").last
    janela.wait_for(state="visible", timeout=30000)
    janela.locator("button:visible, .z-button:visible", has_text=re.compile(r"^\s*Marcar\s*$")).first.click()
    log("Cliquei em Marcar.")
    esperar_zk(page, 3)
    page.screenshot(path=str(PASTA_LOG / "marcacao.png"), full_page=True)
    msgs = page.evaluate("""() => [...document.querySelectorAll('.z-messagebox-window, .z-window-modal, .z-window-highlighted')]
        .filter(e => e.offsetParent !== null).map(e => e.innerText.replace(/\\s+/g, ' ').trim())""")
    resposta = " / ".join(msgs)
    log("Site respondeu à marcação." if resposta else "Site não abriu janela de resposta.")
    # Fecha eventual aviso (OK/Fechar)
    for txt in ("OK", "Ok", "Fechar"):
        b = page.locator(".z-messagebox-window button:visible", has_text=txt)
        if b.count():
            b.first.click()
            esperar_zk(page)
            break
    return resposta


def eh_da_busca(consulta, busca):
    esp = busca["campos"].get("Especialidade", "")
    return any(esp and esp in " ".join(c.split()) for c in consulta)


def buscar_vagas(estado=None):
    """Faz login uma vez e roda todas as BUSCAS. Retorna {nome: [linhas]}."""
    mat = os.environ["IPSEMG_MATRICULA"].strip()
    dv = os.environ["IPSEMG_DV"].strip()
    senha = os.environ["IPSEMG_SENHA"]
    PASTA_LOG.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="pt-BR", timezone_id="America/Sao_Paulo",
                                viewport={"width": 1280, "height": 900})
        page.set_default_timeout(60000)
        try:
            log("Abrindo login…")
            page.goto(URL_LOGIN, wait_until="domcontentloaded", timeout=120000)
            page.wait_for_selector("input[type=password]", timeout=60000)
            page.get_by_placeholder("Matrícula").fill(mat)
            page.get_by_placeholder("DV").fill(dv)
            page.fill("input[type=password]", senha)
            page.get_by_text("Entrar", exact=True).first.click()

            menu = page.locator("text=Marcar Consulta >> visible=true").first
            try:
                menu.wait_for(state="visible", timeout=120000)
            except PWTimeout:
                corpo = page.inner_text("body")
                if any(t in corpo for t in ("inválidos", "não está cadastrad", "deve ser preenchido")):
                    raise RuntimeError("LOGIN_RECUSADO: o site recusou matrícula/DV/senha.")
                raise
            log("Login ok.")

            agendadas = consultas_agendadas(page)
            # Repositório público: o log do Actions é visível — só a quantidade
            log(f"Consultas já agendadas: {len(agendadas)}")

            resultados = {}
            for i, busca in enumerate(BUSCAS):
                ja = [c for c in agendadas if eh_da_busca(c, busca)]
                if ja:
                    log(f"{busca['nome']}: já tem consulta marcada — não busco nem marco.")
                    resultados[busca["nome"]] = {"agendada": ja[0]}
                    continue
                if estado is not None and estado.get("pausado"):
                    log("Marcação automática pausada (ver estado.json) — só busco.")
                linhas = fazer_busca(page, busca)
                page.screenshot(path=str(PASTA_LOG / f"tela_{i}.png"), full_page=True)
                marcada = None
                if linhas and MARCAR_SOZINHO and not (estado or {}).get("pausado"):
                    vaga = linhas[0]
                    global CLICOU_MARCAR
                    CLICOU_MARCAR = True
                    if estado is not None:
                        # Pausa ANTES de clicar; só despausa se a consulta aparecer na lista.
                        estado["pausado"] = True
                        salvar_estado(estado)
                    resposta = marcar(page, vaga)
                    confirmadas = [c for c in consultas_agendadas(page) if eh_da_busca(c, busca)]
                    marcada = {"vaga": vaga, "resposta": resposta, "confirmada": confirmadas[0] if confirmadas else None}
                    if estado is not None:
                        estado["ultima_marcacao"] = {"quando": agora(),
                                                     "apareceu_na_lista": bool(confirmadas)}
                        if confirmadas:
                            estado["pausado"] = False
                resultados[busca["nome"]] = {"vagas": linhas, "marcada": marcada}
            return resultados
        except Exception:
            try:
                page.screenshot(path=str(PASTA_LOG / "erro.png"), full_page=True)
            except Exception:
                pass
            raise
        finally:
            browser.close()


# ---------------------------------------------------------------- principal
def formatar_vagas(vagas):
    linhas = []
    for v in vagas[:15]:
        partes = [c for c in v if c]
        linhas.append("• " + html.escape(" | ".join(partes)))
    if len(vagas) > 15:
        linhas.append(f"… e mais {len(vagas) - 15}.")
    return "\n".join(linhas)


def main():
    estado = ler_estado()
    estado.setdefault("falhas_seguidas", 0)

    try:
        try:
            vagas = buscar_vagas(estado)
        except Exception as e1:
            if "LOGIN_RECUSADO" in str(e1):
                raise
            log(f"1ª tentativa falhou ({str(e1)[:120]}); tentando de novo…")
            if CLICOU_MARCAR:
                raise  # já clicou em Marcar nesta rodada; não repete
            time.sleep(10)
            vagas = buscar_vagas(estado)
    except Exception as e:
        log(f"ERRO: {e}")
        estado["falhas_seguidas"] += 1
        estado["ultimo_erro"] = f"{agora()} — {str(e)[:300]}"
        login_recusado = "LOGIN_RECUSADO" in str(e)
        if (login_recusado or estado["falhas_seguidas"] == FALHAS_ANTES_DE_AVISAR) \
                and not estado.get("erro_avisado"):
            if login_recusado:
                motivo = "Senha recusada pelo site — atualize o secret IPSEMG_SENHA no GitHub."
            else:
                motivo = f"Falhou {estado['falhas_seguidas']} vezes seguidas."
            erro_txt = str(e)[:300].replace("<", "&lt;").replace(">", "&gt;")
            if telegram(
                f"⚠️ <b>Robô Ipsemg com problema</b>\n{motivo}\n<code>{erro_txt}</code>",
                estado,
            ):
                estado["erro_avisado"] = True
        salvar_estado(estado)
        sys.exit(1)

    agendadas = {n: r["agendada"] for n, r in vagas.items() if "agendada" in r}
    marcadas = {n: r["marcada"] for n, r in vagas.items() if r.get("marcada")}
    vagas = {n: r["vagas"] for n, r in vagas.items() if "vagas" in r}

    for nome, lista in vagas.items():
        log(f"{nome}: {len(lista)} vaga(s)")
        for v in lista:
            log("  " + " | ".join(v))

    for nome, m in marcadas.items():
        detalhes = html.escape(" | ".join(c for c in m["vaga"] if c))
        resp = html.escape(m["resposta"][:400]) if m["resposta"] else "(sem mensagem)"
        if m["confirmada"]:
            telegram(f"✅ <b>CONSULTA MARCADA — {html.escape(nome)}</b>\n\n{detalhes}\n\n"
                     f"Já aparece em 'Cancelar ou Confirmar Consulta'. O robô não marca outra enquanto essa existir.\n"
                     f"Site: <i>{resp}</i>", estado)
        else:
            telegram(f"⚠️ <b>Tentei marcar — {html.escape(nome)}</b>\n\n{detalhes}\n\n"
                     f"Mas a consulta não apareceu na lista de agendadas. Confira no site.\n"
                     f"Site: <i>{resp}</i>\n\nPausei a marcação automática (só aviso de vagas) até você me pedir para religar.",
                     estado)

    if estado.get("erro_avisado"):
        if telegram("✅ Robô Ipsemg voltou a funcionar.", estado):
            estado["erro_avisado"] = False
    estado["falhas_seguidas"] = 0
    estado["ultima_busca_ok"] = agora()

    vistas = estado.get("vagas")
    if not isinstance(vistas, dict):
        vistas = {}

    nomes = [b["nome"] for b in BUSCAS]
    if estado.get("buscas_avisadas") != nomes:
        resumo = "\n".join(
            f"• {n}: " + ("consulta já marcada" if n in agendadas else
                         'sem vaga' if not vagas[n] else str(len(vagas[n])) + ' vaga(s)') for n in nomes
        )
        if telegram(f"🤖 <b>Robô Ipsemg ativo!</b> Checando de hora em hora:\n{resumo}", estado):
            estado["buscas_avisadas"] = nomes
    estado["iniciado"] = True

    for nome, lista in vagas.items():
        anteriores = {json.dumps(v, ensure_ascii=False) for v in vistas.get(nome, [])}
        novas = [v for v in lista if json.dumps(v, ensure_ascii=False) not in anteriores]
        if nome in marcadas:
            vistas[nome] = lista
            continue
        if novas and not telegram(
                f"🔔 <b>VAGA NO IPSEMG — {html.escape(nome)}!</b>\n\n"
                f"{formatar_vagas(novas)}\n\n"
                f"Corre marcar: {URL_SITE}",
                estado,
            ):
            lista = [v for v in lista if v not in novas]  # tenta avisar de novo na próxima
        vistas[nome] = lista

    estado["vagas"] = vistas

    # Sinal de vida: se nada foi avisado nesta rodada, manda um resumo sem som
    if ENVIADAS == 0:
        resumo = " · ".join(
            f"{n}: " + ("consulta marcada" if n in agendadas else
                        "sem vaga" if not vagas.get(n) else f"{len(vagas[n])} vaga(s), já avisada(s)")
            for n in nomes)
        telegram_prints(f"✅ {agora()} — robô rodou ok.\n{html.escape(resumo)}", estado, silenciosa=True)

    # Modo lento só quando TODAS as buscas já têm consulta marcada
    estado["consulta_agendada"] = all(
        n in agendadas or (n in marcadas and marcadas[n]["confirmada"]) for n in nomes)
    salvar_estado(estado)


if __name__ == "__main__":
    main()
