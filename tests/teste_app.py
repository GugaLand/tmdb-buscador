"""Testes do TMDB Buscador.

Rode antes de cada build:   python tests/teste_app.py

- Usa uma pasta de dados temporária: seus favoritos, séries e backups reais não são tocados.
- Faz consultas reais (só leitura) à API do TMDB com a chave do .env, então precisa de internet.
- A interface roda com uma Page falsa: as funções de tela executam de verdade, mas nada é desenhado.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import traceback
from datetime import date
from pathlib import Path

PROJETO = Path(__file__).resolve().parent.parent
dados_tmp = Path(tempfile.mkdtemp(prefix="tmdb_teste_"))
shutil.copy(PROJETO / "favoritos.json", dados_tmp / "favoritos.json")
shutil.copy(PROJETO / ".env", dados_tmp / ".env")
os.environ["FLET_APP_STORAGE_DATA"] = str(dados_tmp)

spec = importlib.util.spec_from_file_location("app", PROJETO / "main.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert m.APP_DIR == dados_tmp
m.DADOS_INICIAIS = dados_tmp / "sem_pacote.json"  # o pacote real do APK não entra nos testes
import flet as ft

falhas = []


def caso(nome):
    def deco(fn):
        try:
            fn()
            print(f"OK   {nome}")
        except Exception:
            falhas.append(nome)
            print(f"FAIL {nome}")
            traceback.print_exc()
        return fn
    return deco


# ---------- Camada de dados ----------
@caso("séries: marcar, contar, próximo episódio, remover")
def _():
    s = {"id": 1, "name": "Teste", "poster_path": None}
    m.acompanhar_serie(s, total_episodios=5, temporadas_info={"1": 3, "2": 2})
    m.marcar_episodios(s, 1, [1, 2], True)
    sv = m.obter_serie(1)
    assert m.contar_episodios_vistos(sv) == 2
    assert m.proximo_episodio_para_ver(sv) == (1, 3)
    m.marcar_episodios(s, 1, [3], True)
    assert m.proximo_episodio_para_ver(m.obter_serie(1)) == (2, 1)
    m.marcar_episodios(s, 1, [1, 2, 3], False)
    assert m.obter_serie(1)["episodios_vistos"] == {}
    assert m.remover_serie(1) and m.carregar_series() == []


@caso("lembretes: criar, obter, remover")
def _():
    m.criar_lembrete({"id": 9, "title": "X", "vote_average": 7.5}, "2099-01-01", True, True)
    lb = m.obter_lembrete(9)
    assert lb["vote_average"] == 7.5 and lb["avisar_estreia"]
    assert m.remover_lembrete(9) and m.obter_lembrete(9) is None


@caso("backup: formato novo, leitura do antigo, importar extras, cópia diária")
def _():
    m.acompanhar_serie({"id": 2, "name": "S"}, total_episodios=1)
    b = m.montar_backup_completo()
    assert b["versao"] == 2 and len(b["filmes"]) == len(m.carregar_favoritos()) > 0 and len(b["series"]) == 1
    assert m.extrair_filmes_backup(b["filmes"]) == b["filmes"]
    assert m.extrair_filmes_backup(b) == b["filmes"]
    assert m.extrair_filmes_backup({"x": 1}) is None
    m.remover_serie(2)
    assert m.importar_extras_backup(b) == 1 and m.obter_serie(2)
    assert m.importar_extras_backup(b) == 0
    m.criar_backup_automatico()
    copias = m.listar_backups_automaticos()
    assert len(copias) == 1 and copias[0].name == f"backup_{date.today():%Y-%m-%d}.json"
    assert m.dias_desde_backup_externo() is None
    m.registrar_backup_externo()
    assert m.dias_desde_backup_externo() == 0
    assert m.gerar_csv_favoritos(m.carregar_favoritos()).startswith(b"\xef\xbb\xbf")
    m.remover_serie(2)


@caso("especiais: datas e virada de ano")
def _():
    assert m.especial_ativo(date(2026, 10, 31))["id"] == "halloween"
    assert m.especial_ativo(date(2026, 12, 30))["id"] == "retrospectiva"
    assert m.especial_ativo(date(2027, 1, 3))["id"] == "retrospectiva"
    assert m.especial_ativo(date(2026, 6, 12))["id"] == "namorados"
    assert m.especial_ativo(date(2026, 4, 10)) is None
    p = m.parametros_especial(m.especial_ativo(date(2027, 1, 3)), date(2027, 1, 3))
    assert p["primary_release_year"] == 2026


# ---------- API real do TMDB ----------
m._carregar_api_key_inicial()
assert m.api_key(), "sem API key"


@caso("API: todos os especiais retornam filmes")
def _():
    for esp in m.ESPECIAIS_SAZONAIS:
        params = m.parametros_especial(esp)
        res = m._api_get("/discover/movie", params).get("results", [])
        kw = params.get("with_keywords")
        print(f"     {esp['emoji']} {esp['titulo']}: {len(res)} filmes" + (f" (palavra-chave {kw})" if kw else "")
              + (f" ex: {res[0]['title']}" if res else ""))
        assert res, esp["id"]


@caso("API: verificar_lembretes (estreia passada, streaming, série com episódio novo)")
def _():
    # Duna (438631) está em streaming no BR; estreia "passada" força aviso
    m.criar_lembrete({"id": 438631, "title": "Duna"}, "2021-10-21", True, True)
    m.acompanhar_serie({"id": 1399, "name": "Game of Thrones"}, ultimo_ep_id=1)  # id antigo => aviso
    avisos = m.verificar_lembretes()
    for a in avisos:
        print("     ", a["emoji"], a["texto"])
    assert any(a["emoji"] == "🍿" for a in avisos)
    assert m.obter_lembrete(438631) is None or not m.obter_lembrete(438631)["avisar_estreia"]
    assert m.obter_serie(1399)["status_tmdb"] == "Ended"
    m.remover_serie(1399)
    m.remover_lembrete(438631)


# ---------- Interface com Page falsa ----------
class FakePlatform:
    def is_mobile(self):
        return True


class FakePage:
    def __init__(self):
        self.dialogs = []
        self.platform = FakePlatform()
        self.navigation_bar = None
        self.views = [ft.View()]

    def update(self):
        pass

    def add(self, *c):
        self.root = c

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def run_thread(self, fn, *a):
        fn(*a)

    def run_task(self, fn, *a):
        pass


page = FakePage()
app = m.TMDBFletApp(page)


def textos(ctrl, acc=None):
    """Coleta todos os textos de uma árvore de controles."""
    acc = [] if acc is None else acc
    if isinstance(ctrl, ft.Text) and ctrl.value:
        acc.append(ctrl.value)
    for attr in ("content", "controls", "title", "actions"):
        v = getattr(ctrl, attr, None)
        for c in (v if isinstance(v, list) else [v]):
            if isinstance(c, ft.Control):
                textos(c, acc)
    return acc


@caso("UI: abas da navegação incluem Séries")
def _():
    labels = [d.label for d in page.navigation_bar.destinations]
    assert labels == ["Explorar", "Em Alta", "Cinemas", "Séries", "Favoritos"], labels
    t = " ".join(textos(app.header_container))
    esp = m.especial_ativo()
    assert "📅 Especiais" in t and (not esp or f"{esp['emoji']} {esp['titulo']}" in t)


@caso("UI: especial da época abre lista paginada")
def _():
    app._abrir_especial(m.especial_ativo() or m.ESPECIAIS_SAZONAIS[0])
    assert app.resultados and app._busca_paginacao["endpoint"] == "/discover/movie"
    assert app.current_view == "lista"
    app._carregar_mais_resultados()
    assert app._busca_paginacao["page"] == 2


@caso("UI: diálogo de especiais")
def _():
    page.dialogs.clear()
    app._abrir_dialog_especiais()
    assert "AGORA" in " ".join(textos(page.dialogs[-1]))


@caso("UI: aba Séries, em alta, busca, detalhe, temporada e episódios")
def _():
    page.navigation_bar.selected_index = 3
    app._on_nav_change(None)
    assert app.current_view == "series" and app._aba_series == "alta"
    assert app.series_items.controls
    app.entry_busca_serie.value = "Breaking Bad"
    app._buscar_series()
    serie = app._series_lista_atual[0][0]
    app._carregar_detalhes_serie(serie)
    assert app.current_view == "serie_detalhe"
    assert 1 in app._temporadas_ui
    app._alternar_temporada(1)
    ui = app._temporadas_ui[1]
    assert ui["carregado"] and len(ui["checks"]) == 7, len(ui["checks"])
    app._on_check_episodio(1, 1, True)
    sv = m.obter_serie(serie["id"])
    assert sv and m.contar_episodios_vistos(sv) == 1 and sv["total_episodios"] == 62
    assert ui["lbl"].value == "1/7"
    app._marcar_temporada(1, True)
    assert ui["lbl"].value == "✓ 7/7" and all(c.value for c in ui["checks"].values())
    print("     ", app._lbl_progresso_serie.value)
    assert "Continuar: T2E1" in app._lbl_progresso_serie.value
    app._voltar_series()
    app._carregar_aba_series("minhas")
    t = " ".join(textos(app.series_items))
    print("      card:", [x for x in textos(app.series_items) if "eps" in x or "Continuar" in x])
    assert "7/62 eps" in t and "Continuar: T2E1" in t
    for aba in ("avaliadas", "no_ar"):
        app._carregar_aba_series(aba)
        assert app.series_items.controls, aba


@caso("UI: série em exibição com próximo episódio e parar de acompanhar")
def _():
    res = m._api_get("/tv/on_the_air").get("results", [])
    app._carregar_detalhes_serie(res[0])
    app._alternar_seguir_serie()
    assert m.obter_serie(res[0]["id"])
    app._alternar_seguir_serie()  # sem episódios: remove direto
    assert m.obter_serie(res[0]["id"]) is None


@caso("UI: detalhe de filme futuro mostra 'Me avise' e cria lembrete")
def _():
    futuros = [f for f in m._api_get("/movie/upcoming", {"region": "BR"}).get("results", [])
               if (f.get("release_date") or "") > date.today().isoformat()]
    app._carregar_detalhes(futuros[0])
    assert "🔔 Me avise" in " ".join(textos(app.detalhe_scroll))
    btn = next(c for c in app.detalhe_scroll.controls[0].controls if "Me avise" in " ".join(textos(c)))
    btn.on_click(None)
    lb = m.obter_lembrete(futuros[0]["id"])
    assert lb and lb["avisar_estreia"], lb
    assert "🔔 Lembrete ativo" in " ".join(textos(app.detalhe_scroll))
    page.dialogs.clear()
    app._abrir_lembretes()
    t = " ".join(textos(page.dialogs[-1]))
    assert futuros[0]["title"] in t and "Estreia em" in t
    print("      lembrete:", futuros[0]["title"], lb["estreia_br"])


@caso("UI: avisos de lembretes abrem o detalhe")
def _():
    page.dialogs.clear()
    lb = m.carregar_lembretes()[0]
    app._mostrar_avisos_lembretes([{"emoji": "🍿", "texto": "teste", "filme": lb}])
    linha = page.dialogs[-1].content.controls[0]
    linha.on_click(None)
    assert app.current_view == "detalhe" and app.filme_atual["id"] == lb["id"]


@caso("UI: diálogo de backup, cópias automáticas e restauração")
def _():
    page.dialogs.clear()
    app._abrir_dialog_exportar()
    t = " ".join(textos(page.dialogs[-1]))
    assert "Último backup" in t and "Cópias automáticas" in t
    app._abrir_backups_automaticos()
    dlg = page.dialogs[-1]
    linha = dlg.content.controls[1]
    linha.on_click(None)  # abre confirmação
    confirma = page.dialogs[-1]
    copia = json.loads(m.listar_backups_automaticos()[0].read_text(encoding="utf-8"))
    m.acompanhar_serie({"id": 555, "name": "Depois da cópia"})
    confirma.actions[1].on_click(None)
    assert [x["id"] for x in m.carregar_series()] == [x["id"] for x in copia["series"]]
    assert m.obter_serie(555) is None and len(m.carregar_favoritos()) == len(copia["filmes"])


@caso("UI: lembrete de backup aparece como SnackBar com ação")
def _():
    cfg = m.carregar_config_app()
    cfg.pop("ultimo_backup_externo", None)
    cfg.pop("backup_lembrado_em", None)
    m.salvar_config_app(cfg)
    page.dialogs.clear()
    app._lembrar_backup_se_preciso()
    sb = page.dialogs[-1]
    assert isinstance(sb, ft.SnackBar) and sb.action.label == "Fazer agora"
    page.dialogs.clear()
    app._lembrar_backup_se_preciso()  # não repete na mesma semana
    assert not page.dialogs


@caso("UI: importar backup novo (dict) e antigo (lista)")
def _():
    b = m.montar_backup_completo()
    b["series"] = [{"id": 77, "name": "Importada", "episodios_vistos": {"1": [1]}}]
    assert m.importar_extras_backup(b) == 1
    filmes = m.extrair_filmes_backup(json.loads(json.dumps(b)))
    assert m.importar_favoritos_json(filmes) == (0, 0)


@caso("UI: painel de Ferramentas abre e cada botão roda sem erro")
def _():
    import asyncio
    page.dialogs.clear()
    app._abrir_ferramentas()
    sheet = page.dialogs[-1]
    assert isinstance(sheet, ft.BottomSheet)
    linhas = [c for c in sheet.content.content.controls if isinstance(c, ft.Row)]
    tiles = [t for r in linhas for t in r.controls]
    assert len(tiles) == 25, len(tiles)
    nomes = []
    for t in tiles:
        nome = t.content.controls[1].value
        if nome == "Match Amigo":
            continue  # abre o seletor de arquivos nativo
        page.dialogs[:] = [sheet]
        asyncio.run(t.on_click(None))
        nomes.append(nome)
    print("      ok:", ", ".join(nomes))


@caso("UI: Explorar sem atalhos duplicados e streamings no painel de filtros")
def _():
    t = " ".join(textos(app.header_container))
    assert "🔥 Em Alta" not in t and "⚙️ Filtros" not in t
    assert "🔴 Netflix" in " ".join(textos(app.filtros_container))


@caso("UI: diálogos usam o helper e o tema escuro foi definido")
def _():
    assert page.dark_theme.dialog_theme.bgcolor == m.COR_CARD
    page.dialogs.clear()
    app._abrir_dialog_api_key(obrigatorio=True)
    d = page.dialogs[-1]
    assert d.modal is True and len(d.actions) == 1

@caso("UI: diálogos do detalhe (avaliação, ingresso, preview de imagem, parar de seguir com episódios)")
def _():
    import asyncio
    fav = m.carregar_favoritos()[0]
    app._carregar_detalhes(fav, de_favoritos=True)
    for metodo in (app._editar_nota_pessoal, app._abrir_dialog_ingresso):
        page.dialogs.clear()
        metodo()
        assert page.dialogs, metodo.__name__
    page.dialogs.clear()
    from PIL import Image
    img = Image.new("RGB", (10, 10))
    app._exibir_preview_imagem("Teste", img, m.imagem_png(img), "t.png")
    assert page.dialogs
    # gerar ingresso de verdade (baixa pôster + PIL)
    page.dialogs.clear()
    app._abrir_dialog_ingresso()
    dlg = page.dialogs[-1]
    confirmar = dlg.actions[-1]
    r = confirmar.on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)
    assert any("Ingresso" in " ".join(textos(d)) for d in page.dialogs), [type(d).__name__ for d in page.dialogs]
    # série com episódios marcados pede confirmação
    app._carregar_detalhes_serie({"id": 1396, "name": "Breaking Bad"})
    app._alternar_temporada(1)
    app._on_check_episodio(1, 1, True)
    page.dialogs.clear()
    app._alternar_seguir_serie()
    assert page.dialogs and "Parar de acompanhar?" in " ".join(textos(page.dialogs[-1]))
    page.dialogs[-1].actions[-1].on_click(None)
    assert m.obter_serie(1396) is None


@caso("UI: diário abre o editor de data")
def _():
    page.dialogs.clear()
    app._abrir_diario()
    dlg = page.dialogs[-1]
    botoes = []
    def coletar(c):
        if isinstance(c, ft.Button) and c.on_click and "📅" in " ".join(textos(c)):
            botoes.append(c)
        for attr in ("content", "controls"):
            v = getattr(c, attr, None)
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, ft.Control):
                    coletar(x)
    coletar(dlg)
    print("      botões de data no diário:", len(botoes))

class EventoVoltar:
    """Imita o evento on_confirm_pop: guarda a resposta dada pelo app."""

    def __init__(self):
        self.resposta = None
        self.control = self

    async def confirm_pop(self, sair):
        self.resposta = sair


def voltar():
    import asyncio
    ev = EventoVoltar()
    asyncio.run(app._on_voltar_sistema(ev))
    return ev.resposta


@caso("Voltar do Android: detalhe → lista, abas → Explorar, e só sai com dois toques")
def _():
    raiz = page.views[0]
    assert raiz.can_pop is False and raiz.on_confirm_pop
    app._carregar_detalhes(m.carregar_favoritos()[0], de_favoritos=True)
    assert app.current_view == "detalhe"
    assert voltar() is False and app.current_view == "favoritos"
    assert voltar() is False and app.current_view == "lista" and page.navigation_bar.selected_index == 0
    app._carregar_detalhes_serie({"id": 1396, "name": "Breaking Bad"})
    assert voltar() is False and app.current_view == "series"
    assert voltar() is False and app.current_view == "lista"
    app.filtros_container.visible = True
    assert voltar() is False and not app.filtros_container.visible
    app._ultimo_voltar = 0
    assert voltar() is False  # 1º toque só avisa
    assert voltar() is True  # 2º toque seguido fecha


@caso("Cache: repetida sai do aparelho, cópia independente, e sem internet usa a última salva")
def _():
    import requests as rq

    avisos = []
    m.ESTADO.ao_offline = lambda: avisos.append(1)
    original = m.requests.get

    def sem_rede(*a, **k):
        raise rq.ConnectionError("offline")

    try:
        d1 = m._api_get("/movie/603")
        d1["title"] = "ALTERADO"
        chamadas = []
        m.requests.get = lambda *a, **k: chamadas.append(1) or original(*a, **k)
        d2 = m._api_get("/movie/603")
        assert not chamadas, "deveria vir do cache"
        assert d2["title"] != "ALTERADO"
        m.requests.get = sem_rede
        d3 = m._api_get("/movie/603", fresco=True)
        assert d3["id"] == 603 and avisos, "sem internet deveria usar a cópia salva e avisar"
        try:
            m._api_get("/movie/999999999", fresco=True)
            raise AssertionError("sem cópia salva, o erro deveria subir")
        except rq.ConnectionError:
            pass
        m.requests.get = original
        img = m.baixar_imagem(d3["poster_path"], m.POSTER_THUMB)
        m.requests.get = sem_rede
        assert img and m.baixar_imagem(d3["poster_path"], m.POSTER_THUMB) == img
        assert isinstance(m.src_imagem(d3["poster_path"]), bytes)
    finally:
        m.requests.get = original
        m.ESTADO.ao_offline = app._avisar_offline
    try:
        m._api_get("/movie/999999999")
        raise AssertionError("404 deveria subir")
    except rq.HTTPError:
        pass


@caso("Séries nas estatísticas, conquistas e Wrapped")
def _():
    app._carregar_detalhes_serie({"id": 1396, "name": "Breaking Bad"})
    app._alternar_temporada(1)
    app._marcar_temporada(1, True)
    sv = m.obter_serie(1396)
    assert sv.get("duracao_ep"), "duração do episódio deveria ser salva"
    rs = m.resumo_series()
    assert rs["episodios"] >= 7 and rs["minutos"] >= 7 * 40, rs
    page.dialogs.clear()
    app._mostrar_estatisticas()
    t = " ".join(textos(page.dialogs[-1]))
    assert "📺 Séries" in t and "Breaking Bad" in t and "somando filmes e séries" in t
    page.dialogs.clear()
    app._abrir_conquistas()
    t = " ".join(textos(page.dialogs[-1]))
    assert "Primeiro Episódio" in t and "de 16 conquistas" in t
    img = m.gerar_wrapped_png(m.carregar_favoritos(), None, rs)
    assert img.size == (1080, 1920)
    print("      ", rs["episodios"], "episódios,", rs["minutos"] // 60, "h de séries")

@caso("Página do ator: abre pelo elenco, filme da filmografia volta para ela, e volta ao filme de origem")
def _():
    duna = m._api_get("/movie/438631")
    app._carregar_detalhes(duna)
    origem = app.filme_atual
    pill = next(c for c in app.detalhe_scroll.controls[1].controls[1].content.controls if isinstance(c, ft.Row)
                and "Elenco:" in " ".join(textos(c)))
    botao_ator = pill.controls[1]
    botao_ator.on_click(None)
    assert app.current_view == "pessoa", app.current_view
    t = " ".join(textos(app.pessoa_view))
    assert "Você viu" in t and "🎬 Filmes" in t, t[:200]
    print("      ", app._pessoa_atual["name"], "-", [x for x in textos(app.pessoa_view) if x.startswith("🎬 Você viu")][0])
    card = next(c for c in app.pessoa_scroll.controls if isinstance(c, ft.Container) and c.on_click and "1." in " ".join(textos(c)))
    card.on_click(None)
    assert app.current_view == "detalhe" and app.filme_atual is not origem
    assert voltar() is False and app.current_view == "pessoa"
    assert voltar() is False and app.current_view == "detalhe" and app.filme_atual["id"] == 438631
    assert voltar() is False and app.current_view == "lista"


@caso("Minhas Listas: criar pelo detalhe, listar, card, renomear e apagar")
def _():
    fav = m.carregar_favoritos()[0]
    app._carregar_detalhes(fav, de_favoritos=True)
    page.dialogs.clear()
    app._abrir_dialog_listas_filme()
    dlg = page.dialogs[-1]
    campo = next(c for c in dlg.content.controls if isinstance(c, ft.TextField))
    campo.value = "Terror de outubro"
    dlg.actions[-1].on_click(None)
    assert "Terror de outubro" in m.obter_campo_favorito(fav["id"], "etiquetas")
    page.dialogs.clear()
    app._abrir_minhas_listas()
    t = " ".join(textos(page.dialogs[-1]))
    assert "Terror de outubro" in t and "1 filme(s)" in t
    m.renomear_etiqueta("Terror de outubro", "Halloween 2026")
    assert m.obter_campo_favorito(fav["id"], "etiquetas") == ["Halloween 2026"] or "Halloween 2026" in m.obter_campo_favorito(fav["id"], "etiquetas")
    m.renomear_etiqueta("Halloween 2026", None)
    assert "Halloween 2026" not in (m.obter_campo_favorito(fav["id"], "etiquetas") or [])
    # card da lista
    m.atualizar_favorito(fav["id"], etiquetas=["Teste Card"])
    page.dialogs.clear()
    app._abrir_minhas_listas()
    linha = next(c for c in page.dialogs[-1].content.controls if "Teste Card" in " ".join(textos(c)))
    botao_card = [c for c in linha.content.controls[1].controls if isinstance(c, ft.IconButton)][0]
    page.dialogs.clear()
    botao_card.on_click(None)
    assert any("Card da lista" in " ".join(textos(d)) for d in page.dialogs)


@caso("Meus Streamings: destaque no detalhe e Assistir Agora")
def _():
    wp = m._api_get("/movie/438631/watch/providers")
    ids = m.provedores_assinatura_br_ids(wp)
    assert ids, "Duna deveria estar em algum streaming no BR"
    m.salvar_meus_streamings(list(ids))
    app._carregar_detalhes(m._api_get("/movie/438631"))
    assert "✅ Está no seu" in " ".join(textos(app.detalhe_scroll))
    m.adicionar_favorito(m._api_get("/movie/438631"))
    page.dialogs.clear()
    app._abrir_assistir_agora()
    t = " ".join(textos(page.dialogs[-1]))
    assert "Assistir Agora" in t and "Duna" in t, t[:300]
    m.salvar_meus_streamings([])
    page.dialogs.clear()
    app._abrir_assistir_agora()  # sem streamings: pede para escolher
    assert "Quais streamings" in " ".join(textos(page.dialogs[-1]))


@caso("Card da crítica: botão aparece com nota e a imagem é gerada")
def _():
    fav = m.carregar_favoritos()[0]
    m.atualizar_favorito(fav["id"], nota_pessoal=8.5, comentario_pessoal="Visual incrível, roteiro corrido no fim.")
    app._carregar_detalhes(fav, de_favoritos=True)
    assert "📝 Card da Crítica" in " ".join(textos(app.detalhe_scroll))
    page.dialogs.clear()
    app._gerar_card_critica()
    assert any("Sua Crítica" in " ".join(textos(d)) for d in page.dialogs)
    img = m.gerar_critica_png({**fav, "nota_pessoal": 7.5, "citacao_favorita": "Ao infinito e além"}, None)
    assert img.size == (1080, 1920)
    img.save(Path(tempfile.gettempdir()) / "tmdb_critica_teste.png")

def preencher_form_cinema(dlg, dia="", mes=0, cinema=None, preco=None, salvar=True):
    """Preenche o formulário de ida ao cinema (dia e mês vazios = não lembra a data) e toca em salvar."""
    linha = next(c for c in dlg.content.controls if isinstance(c, ft.Row) and any(isinstance(x, ft.Dropdown) for x in c.controls))
    c_dia, dd_mes, _ = linha.controls
    c_dia.value, dd_mes.value = str(dia), str(mes)
    campos = [c for c in dlg.content.controls if isinstance(c, ft.TextField)]  # cinema e preço
    if cinema is not None:
        campos[0].value = cinema
    if preco is not None:
        campos[1].value = preco
    if salvar:
        dlg.actions[-1].on_click(None)


def erro_do_form(dlg):
    return next(c.value for c in dlg.content.controls if isinstance(c, ft.Text) and c.color == m.COR_FAVORITO)


@caso("Cinema do Ano: data opcional (completa, só mês ou só ano) e preço")
def _():
    hoje = date.today()
    assert m.montar_data_sessao(2025, 3, 5) == "2025-03-05"
    assert m.montar_data_sessao(2025, 3) == "2025-03"
    assert m.montar_data_sessao(2025) == "2025"
    assert m.partes_data_sessao("2025-03-05") == (2025, 3, 5)
    assert m.partes_data_sessao("2025-03") == (2025, 3, None)
    assert m.partes_data_sessao("2025") == (2025, None, None)
    assert m.formatar_data_sessao("2025-03") == "Março de 2025" and m.formatar_data_sessao("2025") == "2025 (sem data)"
    for args, trecho in (
        ((2025, None, 5), "Escolha o mês"),
        ((2025, 2, 31), "não existe"),
        ((hoje.year + 1,), "não chegou"),
    ):
        try:
            m.montar_data_sessao(*args)
            raise AssertionError(args)
        except ValueError as ex:
            assert trecho in str(ex), str(ex)
    assert m.ler_preco("R$ 1.234,50") == 1234.5 and m.ler_preco("32") == 32.0 and m.ler_preco("") is None
    assert m.formatar_reais(1234.5) == "R$ 1.234,50"
    try:
        m.ler_preco("dez reais")
        raise AssertionError("preço inválido aceito")
    except ValueError:
        pass


@caso("Cinema do Ano: filme visto 2x conta 2x em tudo, sessões sem data, edição, remoção, backup e card")
def _():
    m.salvar_sessoes_cinema([])
    ano = date.today().year
    duna = m._api_get("/movie/438631")

    # 1ª ida com data completa, pelo formulário (busca duração e gêneros na API)
    page.dialogs.clear()
    app._abrir_form_sessao_cinema(duna, ano=ano)
    preencher_form_cinema(page.dialogs[-1], dia=1, mes=1, cinema="Cinemark", preco="32,50")
    # 2ª ida ao mesmo filme, sem lembrar a data: o formulário avisa e aceita
    page.dialogs.clear()
    app._abrir_form_sessao_cinema(duna, ano=ano)
    assert "Esta será a 2ª vez" in " ".join(textos(page.dialogs[-1]))
    preencher_form_cinema(page.dialogs[-1], preco="R$ 20")
    assert "Busque o próximo" in " ".join(textos(page.dialogs[-1])), "depois de salvar volta para a busca"
    datas = sorted(s["data"] for s in m.carregar_sessoes_cinema())
    assert datas == [str(ano), f"{ano}-01-01"], datas
    # erros de data aparecem no formulário
    for dia, mes, trecho in ((5, 0, "Escolha o mês"), (31, 2, "não existe"), ("x", 1, "Dia inválido")):
        page.dialogs.clear()
        app._abrir_form_sessao_cinema(duna, ano=ano)
        preencher_form_cinema(page.dialogs[-1], dia=dia, mes=mes)
        assert trecho in erro_do_form(page.dialogs[-1]), (dia, mes)
    # filme sem detalhes (só o mês) e uma sessão de outro ano (só o ano)
    m.registrar_sessao_cinema({"id": 1, "title": "Sem detalhes"}, f"{ano}-01")
    m.registrar_sessao_cinema({"id": 2, "title": "Ano passado"}, str(ano - 1))

    r = m.resumo_cinema(ano)
    assert r["total"] == 3 and r["filmes"] == 2, (r["total"], r["filmes"])
    assert r["reprises"][0][0]["id"] == 438631 and r["reprises"][0][1] == 2
    assert r["minutos"] == 2 * duna["runtime"] + m.DURACAO_FILME_PADRAO and r["sem_duracao"] == 1
    assert r["gasto"] == 52.5 and r["qtd_precos"] == 2
    assert r["cinemas"] == [("Cinemark", 2)], r["cinemas"]
    assert r["generos"] and all(qtd == 2 for _, qtd in r["generos"]), f"filme visto 2x conta 2x nos gêneros: {r['generos']}"
    assert r["meses"][0] == 2 and r["sem_mes"] == 1 and sum(r["dias_semana"]) == 1
    assert m.resumo_cinema(ano - 1)["total"] == 1
    assert m.anos_com_sessoes()[:2] == [ano, ano - 1]
    assert m.obter_campo_favorito(438631, "assistido")
    print(f"      {r['total']} idas, {r['minutos'] // 60}h, gêneros: {r['generos']}")

    # tela de estatísticas
    page.dialogs.clear()
    app._abrir_cinema_do_ano()
    t = " ".join(textos(page.dialogs[-1]))
    for esperado in ("2x no cinema", "2ª vez no cinema", "Cinemark", "Idas ao cinema", "R$ 52,50", "Mês a mês",
                     "Sem data", "data não lembrada", "1 sessão(ões) sem data", "cada ida conta", "Gênero do ano"):
        assert esperado in t, esperado

    def abrir_sessao(titulo):
        page.dialogs.clear()
        app._abrir_cinema_do_ano()
        lista = page.dialogs[-1].content.content.controls
        linha = next(c for c in lista if isinstance(c, ft.Container) and c.on_click and titulo in " ".join(textos(c)))
        linha.on_click(None)
        return page.dialogs[-1]

    # editar: a sessão só com o mês ganha o dia depois
    form = abrir_sessao("Sem detalhes")
    assert "Editar sessão" in " ".join(textos(form))
    preencher_form_cinema(form, dia=10, mes=1)
    assert any(s["data"] == f"{ano}-01-10" for s in m.carregar_sessoes_cinema())
    # remover tira só aquela ida
    form = abrir_sessao("Sem detalhes")
    remover = next(a for a in form.actions if "Remover" in " ".join(textos(a)))
    remover.on_click(None)
    assert m.resumo_cinema(ano)["total"] == 2

    # botão na tela do filme mostra quantas vezes foi ao cinema
    app._carregar_detalhes(duna)
    assert "🍿 Vi no cinema (2x)" in " ".join(textos(app.detalhe_scroll))

    # backup leva as sessões, sem duplicar ao importar de novo
    b = m.montar_backup_completo()
    assert len(b["cinema"]) == 3
    m.salvar_sessoes_cinema([])
    m.importar_extras_backup(b)
    m.importar_extras_backup(b)
    assert len(m.carregar_sessoes_cinema()) == 3
    m.importar_extras_backup({"series": []}, substituir=True)  # backup sem cinema não apaga as sessões
    assert len(m.carregar_sessoes_cinema()) == 3

    # card para o Status (com e sem datas)
    page.dialogs.clear()
    app._gerar_card_cinema(m.resumo_cinema(ano))
    assert any("Seu" in " ".join(textos(d)) and "no Cinema" in " ".join(textos(d)) for d in page.dialogs)
    img = m.gerar_cinema_ano_png(m.resumo_cinema(ano), m.baixar_imagem(duna["poster_path"], m.POSTER_HD))
    assert img.size == (1080, 1920)
    img.save(Path(tempfile.gettempdir()) / "tmdb_cinema_ano_teste.png")
    assert m.gerar_cinema_ano_png(m.resumo_cinema(ano - 1), None).size == (1080, 1920)
    assert m.gerar_cinema_ano_png(m.resumo_cinema(1990), None).size == (1080, 1920)


@caso("Dados do PC dentro do APK: juntam uma vez só, sem apagar o que está no aparelho")
def _():
    pacote = dados_tmp / "pacote_teste.json"
    filme_pc = {"id": 999001, "title": "Só no PC", "assistido": True}
    sessao_pc = {"sessao_id": "pc0001", "id": 999001, "title": "Só no PC", "data": "2026-03", "generos": ["Drama"]}
    pacote.write_text(json.dumps({"criado_em": "2026-11-18 20:00", "filmes": [filme_pc], "cinema": [sessao_pc]}), encoding="utf-8")
    m.DADOS_INICIAIS = pacote
    try:
        antes_filmes = len(m.carregar_favoritos())
        antes_cinema = len(m.carregar_sessoes_cinema())
        assert m.importar_dados_iniciais() == (1, 1)
        assert len(m.carregar_favoritos()) == antes_filmes + 1
        assert len(m.carregar_sessoes_cinema()) == antes_cinema + 1
        assert m.importar_dados_iniciais() is None, "o mesmo pacote não importa duas vezes"
        assert len(m.carregar_sessoes_cinema()) == antes_cinema + 1
    finally:
        m.DADOS_INICIAIS = dados_tmp / "sem_pacote.json"


shutil.rmtree(dados_tmp, ignore_errors=True)
print("\nFALHAS:", falhas or "nenhuma")
sys.exit(1 if falhas else 0)
