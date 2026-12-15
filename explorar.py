"""
Exploração temporária: lista menus e opções dos combos (sem dados pessoais) para
configurar novas buscas. Rodado pelo robo.py quando existe o arquivo explorar.flag.
"""
import os
import re
import time

from playwright.sync_api import sync_playwright

import robo
from robo import log, esperar_zk

PALAVRAS = re.compile(r"marcar|consulta|exame|odonto|credenc|rede|agend|radio|imagem|cirurg", re.I)

JS_TEXTOS = r"""() => {
  const out = new Set();
  for (const e of document.querySelectorAll('a, button, .z-menuitem, .z-toolbarbutton, .z-button, .z-label, .z-a, span')) {
    if (e.offsetParent === null) continue;
    const t = (e.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length < 70 && e.children.length <= 2) out.add(t);
  }
  return [...out];
}"""

JS_COMBOS = r"""() => {
  const vis = e => e && e.offsetParent !== null;
  const labs = [...document.querySelectorAll('.z-label')].filter(vis);
  return [...document.querySelectorAll('.z-combobox')].filter(vis).map(c => {
    let rot = null;
    for (const l of labs) if (l.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING) rot = l.textContent.trim();
    return [c.id, rot];
  });
}"""


def opcoes(page, cid):
    page.click(f"#{cid}-btn")
    time.sleep(1.2)
    ops = [" ".join(t.split()) for t in page.locator(f"#{cid}-pp li.z-comboitem").all_inner_texts()]
    page.keyboard.press("Escape")
    time.sleep(0.3)
    return ops


def escolher_id(page, cid, texto):
    page.click(f"#{cid}-btn")
    item = page.locator(f"#{cid}-pp li.z-comboitem", has_text=texto).first
    item.wait_for(state="visible", timeout=15000)
    item.click()
    esperar_zk(page, 1.5)


def abrir(page, menu):
    page.goto(robo.URL_SITE, wait_until="domcontentloaded", timeout=120000)
    m = page.locator(f"text={menu} >> visible=true").first
    m.wait_for(state="visible", timeout=120000)
    m.click()
    esperar_zk(page, 2)


def cid_de(page, rotulo):
    return page.evaluate(robo.JS_COMBO_DO_ROTULO, rotulo)


def explorar_menu(page, menu):
    """Lista Local -> Especialidade -> Subespecialidade/Profissional. Nunca loga o combo Beneficiário."""
    log(f"=== MENU: {menu}")
    abrir(page, menu)
    combos = [r for _, r in page.evaluate(JS_COMBOS)]
    log(f"combos: {combos}")
    locais = opcoes(page, cid_de(page, "Local de Atendimento"))
    log(f"Local de Atendimento: {locais}")
    for local in [l for l in locais if "BELO HORIZONTE" in l.upper()][:6]:
        abrir(page, menu)
        escolher_id(page, cid_de(page, "Local de Atendimento"), local)
        esps = opcoes(page, cid_de(page, "Especialidade"))
        log(f"  [{local}] Especialidade: {esps}")
        for esp in [e for e in esps if re.search(r"cirurg|radio|imagem|raio", e, re.I)][:4]:
            abrir(page, menu)
            escolher_id(page, cid_de(page, "Local de Atendimento"), local)
            escolher_id(page, cid_de(page, "Especialidade"), esp)
            for rot in ("Subespecialidade", "Profissional"):
                cid = cid_de(page, rot)
                if cid:
                    log(f"    [{esp}] {rot}: {opcoes(page, cid)}")


def main():
    mat = os.environ["IPSEMG_MATRICULA"].strip()
    dv = os.environ["IPSEMG_DV"].strip()
    senha = os.environ["IPSEMG_SENHA"]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="pt-BR", viewport={"width": 1280, "height": 900})
        page.set_default_timeout(60000)
        page.goto(robo.URL_LOGIN, wait_until="domcontentloaded", timeout=120000)
        page.wait_for_selector("input[type=password]", timeout=60000)
        page.get_by_placeholder("Matrícula").fill(mat)
        page.get_by_placeholder("DV").fill(dv)
        page.fill("input[type=password]", senha)
        page.get_by_text("Entrar", exact=True).first.click()
        page.locator("text=Marcar Consulta >> visible=true").first.wait_for(state="visible", timeout=120000)
        log("Login ok.")
        esperar_zk(page, 2)
        textos = [t for t in page.evaluate(JS_TEXTOS) if PALAVRAS.search(t)]
        log(f"MENUS: {textos}")
        for menu in ["Marcar Consulta Odontológica", "Marcar Consulta Médica"]:
            try:
                explorar_menu(page, menu)
            except Exception as e:
                log(f"falhou em {menu}: {str(e)[:200]}")
        browser.close()


if __name__ == "__main__":
    main()
