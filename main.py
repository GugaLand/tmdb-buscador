import asyncio
import csv
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import uuid
import webbrowser
from collections import Counter
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO, StringIO
from pathlib import Path

import flet as ft
import requests

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def _resolver_app_dir() -> Path:
    storage_data = os.environ.get("FLET_APP_STORAGE_DATA")
    if storage_data:
        pasta = Path(storage_data)
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta
    if getattr(sys, "frozen", False):
        pasta = Path(os.environ.get("APPDATA") or Path.home()) / "TMDB_Buscador"
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta
    return Path(__file__).parent


APP_DIR = _resolver_app_dir()
SCRIPT_DIR = Path(__file__).parent

BASE_URL = "https://api.themoviedb.org/3"
LANGUAGE = "pt-BR"
POSTER_THUMB = "https://image.tmdb.org/t/p/w185"
POSTER_BASE = "https://image.tmdb.org/t/p/w500"
POSTER_HD = "https://image.tmdb.org/t/p/w780"
REQUEST_TIMEOUT = 15

COR_BG = "#0d1117"
COR_CARD = "#161b22"
COR_CARD_HOVER = "#1c2333"
COR_TEXTO = "#c9d1d9"
COR_TEXTO_FRACO = "#8b949e"
COR_DESTAQUE = "#58a6ff"
COR_BOTAO = "#238636"
COR_BOTAO_HOVER = "#2ea043"
COR_BORDA = "#30363d"
COR_FAVORITO = "#f85149"
COR_FAVORITO_HOVER = "#ff6b6b"
COR_ASSISTIDO = "#238636"
COR_ASSISTIDO_HOVER = "#2ea043"
COR_NOTA_PESSOAL = "#f0c040"
COR_TRENDING = "#a855f7"
COR_TRENDING_HOVER = "#c084fc"
COR_RECOMENDA = "#ec4899"
COR_RECOMENDA_HOVER = "#f472b6"

_GENEROS_POR_ID = {}


# --- Estado do app: chave da API e caches em memória ---

class Estado:
    api_key = ""
    favoritos_cache = None
    ao_offline = None


ESTADO = Estado()


def _arq_dados(nome: str) -> Path:
    return APP_DIR / nome


def api_key() -> str:
    return ESTADO.api_key


def _ler_chave_env(arq: Path) -> str:
    try:
        for linha in arq.read_text(encoding="utf-8").splitlines():
            nome, _, valor = linha.partition("=")
            if nome.strip() == "TMDB_API_KEY":
                return valor.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _carregar_api_key_inicial() -> str:
    """Carrega a chave da API do .env da pasta de dados, do .env ao lado do script ou da variável de ambiente."""
    candidatos = [_arq_dados(".env"), SCRIPT_DIR / ".env"]
    ESTADO.api_key = next((c for c in map(_ler_chave_env, candidatos) if c), "")
    if not ESTADO.api_key:
        ESTADO.api_key = os.environ.get("TMDB_API_KEY", "").strip()
    return ESTADO.api_key


def _salvar_api_key(chave: str):
    ESTADO.api_key = chave.strip()
    try:
        _arq_dados(".env").write_text(f"TMDB_API_KEY={ESTADO.api_key}\n", encoding="utf-8")
    except OSError:
        pass


# --- Persistência e Favoritos ---

def carregar_favoritos():
    """Carrega a lista de favoritos (com cache em memória).

    A primeira execução copia o favoritos.json que vem junto do app (ex.: dentro do APK).
    """
    if ESTADO.favoritos_cache is not None:
        return list(ESTADO.favoritos_cache)
    arq_dados = _arq_dados("favoritos.json")
    for arq in [arq_dados, SCRIPT_DIR / "favoritos.json"]:
        if arq.exists():
            try:
                ESTADO.favoritos_cache = json.loads(arq.read_text(encoding="utf-8"))
                if arq != arq_dados and not arq_dados.exists():
                    try:
                        arq_dados.write_text(
                            json.dumps(ESTADO.favoritos_cache, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
                return list(ESTADO.favoritos_cache)
            except (json.JSONDecodeError, OSError):
                pass
    ESTADO.favoritos_cache = []
    return []


def salvar_favoritos(favoritos):
    """Salva a lista de favoritos e atualiza o cache."""
    try:
        _arq_dados("favoritos.json").write_text(json.dumps(favoritos, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    ESTADO.favoritos_cache = list(favoritos)


def _obter_fav(filme_id, lista=None):
    """Busca um filme pelo ID dentro da lista de favoritos."""
    fonte = lista if lista is not None else carregar_favoritos()
    return next((f for f in fonte if f.get("id") == filme_id), None)


def eh_favorito(filme_id):
    """Verifica se um filme está nos favoritos."""
    return _obter_fav(filme_id) is not None


def obter_campo_favorito(filme_id, campo, padrao=None):
    """Retorna um campo específico de um filme favoritado (ou o valor padrão)."""
    fav = _obter_fav(filme_id)
    return fav.get(campo, padrao) if fav else padrao


def adicionar_favorito(filme):
    """Adiciona um filme aos favoritos. Retorna True se adicionado, False se já existia."""
    favoritos = carregar_favoritos()
    if _obter_fav(filme.get("id"), favoritos):
        return False
    generos = (
        filme.get("generos")
        or [g["name"] for g in filme.get("genres", []) if isinstance(g, dict) and "name" in g]
        or [_GENEROS_POR_ID[gid] for gid in filme.get("genre_ids", []) if gid in _GENEROS_POR_ID]
    )
    campos = [
        ("id", None),
        ("title", ""),
        ("original_title", ""),
        ("original_language", ""),
        ("release_date", ""),
        ("vote_average", 0),
        ("poster_path", None),
        ("overview", ""),
    ]
    novo = {k: filme.get(k, padrao) for k, padrao in campos}
    novo.update(
        {
            "generos": generos,
            "assistido": bool(filme.get("assistido", False)),
            "adicionado_em": filme.get("adicionado_em") or datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    )
    for extra in (
        "nota_pessoal",
        "comentario_pessoal",
        "citacao_favorita",
        "nota_spoiler",
        "etiquetas",
        "duracao",
        "assistido_em",
        "paises",
    ):
        if filme.get(extra) not in (None, "", []):
            novo[extra] = list(filme[extra]) if isinstance(filme[extra], list) else filme[extra]
    favoritos.append(novo)
    salvar_favoritos(favoritos)
    return True


def remover_favorito(filme_id):
    """Remove um filme dos favoritos. Retorna True se removido."""
    favoritos = carregar_favoritos()
    nova_lista = [f for f in favoritos if f.get("id") != filme_id]
    if len(nova_lista) < len(favoritos):
        salvar_favoritos(nova_lista)
        return True
    return False


def atualizar_favorito(filme_id, filme_dados=None, **campos):
    """Atualiza múltiplos campos de um favorito em uma única gravação (auto-favorita se houver valor)."""
    favoritos = carregar_favoritos()
    alvo = _obter_fav(filme_id, favoritos)
    if not alvo:
        if any(v not in (None, "", []) for v in campos.values()) and filme_dados is not None:
            adicionar_favorito(filme_dados)
            favoritos = carregar_favoritos()
            alvo = _obter_fav(filme_id, favoritos)
        if not alvo:
            return False
    for campo, valor in campos.items():
        if campo == "etiquetas" and valor is not None:
            valor = list(dict.fromkeys(t.strip() for t in valor if t and t.strip()))
        elif campo in ("comentario_pessoal", "citacao_favorita", "nota_spoiler") and isinstance(valor, str):
            valor = valor.strip()
        if valor in (None, "", []):
            alvo.pop(campo, None)
        else:
            alvo[campo] = valor
    salvar_favoritos(favoritos)
    return True


def alternar_assistido(filme_id):
    """Alterna o status de assistido de um filme e retorna o novo status."""
    favoritos = carregar_favoritos()
    alvo = _obter_fav(filme_id, favoritos)
    if alvo:
        novo_status = not alvo.get("assistido", False)
        alvo["assistido"] = novo_status
        if novo_status and not alvo.get("assistido_em"):
            alvo["assistido_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        salvar_favoritos(favoritos)
        return novo_status
    return False


def importar_favoritos_json(dados_importados: list, substituir: bool = False) -> tuple[int, int]:
    """Importa uma lista de filmes JSON para os favoritos (mesclando ou substituindo). Retorna (adicionados, atualizados)."""
    itens_validos = [
        item for item in dados_importados
        if isinstance(item, dict) and item.get("id") and item.get("title")
    ]
    if substituir:
        salvar_favoritos(itens_validos)
        return len(itens_validos), 0

    atuais = carregar_favoritos()
    mapa = {f.get("id"): f for f in atuais if isinstance(f, dict) and f.get("id")}
    adicionados = 0
    atualizados = 0

    for item in itens_validos:
        fid = item["id"]
        if fid not in mapa:
            atuais.append(item)
            mapa[fid] = item
            adicionados += 1
        else:
            existente = mapa[fid]
            mudou = False
            for chave in (
                "nota_pessoal",
                "comentario_pessoal",
                "citacao_favorita",
                "nota_spoiler",
                "etiquetas",
                "assistido",
                "assistido_em",
                "duracao",
                "generos",
                "paises",
                "poster_path",
                "overview",
            ):
                val_imp = item.get(chave)
                if val_imp not in (None, "", [], False) and existente.get(chave) in (None, "", [], False):
                    existente[chave] = val_imp
                    mudou = True
            if mudou:
                atualizados += 1

    salvar_favoritos(atuais)
    return adicionados, atualizados


def carregar_config_app() -> dict:
    """Carrega configurações extras do app (ex: recorde do quiz)."""
    if _arq_dados("config_app.json").exists():
        try:
            dados = json.loads(_arq_dados("config_app.json").read_text(encoding="utf-8"))
            if isinstance(dados, dict):
                return dados
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def salvar_config_app(dados: dict):
    """Salva configurações extras do app."""
    try:
        _arq_dados("config_app.json").write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# --- Séries, Lembretes e Backup ---

BACKUP_MAX_COPIAS = 7
BACKUP_LEMBRAR_DIAS = 30


def _ler_lista_json(arq: Path) -> list:
    if arq.exists():
        try:
            dados = json.loads(arq.read_text(encoding="utf-8"))
            if isinstance(dados, list):
                return dados
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _gravar_lista_json(arq: Path, dados: list):
    try:
        arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def carregar_series():
    return _ler_lista_json(_arq_dados("series.json"))


def salvar_series(series):
    _gravar_lista_json(_arq_dados("series.json"), series)


def obter_serie(serie_id, lista=None):
    fonte = lista if lista is not None else carregar_series()
    return next((s for s in fonte if s.get("id") == serie_id), None)


def _obter_ou_criar_serie(series: list, serie: dict) -> dict:
    alvo = obter_serie(serie.get("id"), series)
    if alvo is None:
        campos = [
            ("id", None),
            ("name", ""),
            ("original_name", ""),
            ("first_air_date", ""),
            ("vote_average", 0),
            ("poster_path", None),
            ("overview", ""),
        ]
        alvo = {k: serie.get(k, padrao) for k, padrao in campos}
        alvo["episodios_vistos"] = {}
        alvo["adicionado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        series.append(alvo)
    return alvo


def acompanhar_serie(serie: dict, **campos) -> dict:
    """Adiciona (ou atualiza) uma série em Minhas Séries."""
    series = carregar_series()
    alvo = _obter_ou_criar_serie(series, serie)
    alvo.update({k: v for k, v in campos.items() if v is not None})
    salvar_series(series)
    return alvo


def remover_serie(serie_id):
    series = carregar_series()
    restantes = [s for s in series if s.get("id") != serie_id]
    if len(restantes) < len(series):
        salvar_series(restantes)
        return True
    return False


def marcar_episodios(serie: dict, temporada: int, episodios: list, visto: bool) -> dict:
    """Marca/desmarca episódios como vistos (a série entra em Minhas Séries automaticamente)."""
    series = carregar_series()
    alvo = _obter_ou_criar_serie(series, serie)
    vistos = alvo.setdefault("episodios_vistos", {})
    chave = str(temporada)
    atual = set(vistos.get(chave, []))
    atual = atual | set(episodios) if visto else atual - set(episodios)
    if atual:
        vistos[chave] = sorted(atual)
    else:
        vistos.pop(chave, None)
    if visto:
        alvo["ultimo_visto_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    salvar_series(series)
    return alvo


def contar_episodios_vistos(serie: dict) -> int:
    return sum(len(eps) for temp, eps in (serie.get("episodios_vistos") or {}).items() if temp != "0")


def proximo_episodio_para_ver(serie: dict):
    """Primeiro episódio não visto (temporada, episódio), usando a contagem salva por temporada."""
    vistos = serie.get("episodios_vistos") or {}
    temporadas = serie.get("temporadas_info") or {}
    for temp in sorted(temporadas, key=int):
        if temp == "0":
            continue
        ja_vistos = set(vistos.get(temp, []))
        for ep in range(1, int(temporadas[temp]) + 1):
            if ep not in ja_vistos:
                return int(temp), ep
    return None


DURACAO_EP_PADRAO = 45


def resumo_series(series=None) -> dict:
    """Números das séries vistas: episódios, minutos (pela duração média do episódio), concluídas e ranking."""
    series = carregar_series() if series is None else series
    vistos = {s.get("id"): contar_episodios_vistos(s) for s in series}
    concluidas = [s for s in series if s.get("total_episodios") and vistos[s.get("id")] >= s["total_episodios"]]
    generos = {}
    for s in series:
        if vistos[s.get("id")]:
            for g in s.get("generos") or []:
                generos[g] = generos.get(g, 0) + 1
    return {
        "total": len(series),
        "episodios": sum(vistos.values()),
        "minutos": sum(vistos[s.get("id")] * (s.get("duracao_ep") or DURACAO_EP_PADRAO) for s in series),
        "concluidas": len(concluidas),
        "ranking": sorted(((s, vistos[s.get("id")]) for s in series if vistos[s.get("id")]), key=lambda x: x[1], reverse=True),
        "generos": generos,
    }


def carregar_lembretes():
    return _ler_lista_json(_arq_dados("lembretes.json"))


def salvar_lembretes(lembretes):
    _gravar_lista_json(_arq_dados("lembretes.json"), lembretes)


def obter_lembrete(filme_id, lista=None):
    fonte = lista if lista is not None else carregar_lembretes()
    return next((lb for lb in fonte if lb.get("id") == filme_id), None)


def criar_lembrete(filme: dict, estreia_iso: str, avisar_estreia: bool, avisar_streaming: bool):
    lembretes = [lb for lb in carregar_lembretes() if lb.get("id") != filme.get("id")]
    lembretes.append(
        {
            "id": filme.get("id"),
            "title": filme.get("title", ""),
            "poster_path": filme.get("poster_path"),
            "release_date": filme.get("release_date", ""),
            "original_title": filme.get("original_title", ""),
            "vote_average": filme.get("vote_average", 0),
            "overview": filme.get("overview", ""),
            "estreia_br": estreia_iso or "",
            "avisar_estreia": avisar_estreia,
            "avisar_streaming": avisar_streaming,
            "criado_em": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    )
    salvar_lembretes(lembretes)


def remover_lembrete(filme_id):
    lembretes = carregar_lembretes()
    restantes = [lb for lb in lembretes if lb.get("id") != filme_id]
    if len(restantes) < len(lembretes):
        salvar_lembretes(restantes)
        return True
    return False


# --- Cinema do Ano: cada ida ao cinema é uma sessão (o mesmo filme pode aparecer mais de uma vez) ---

DURACAO_FILME_PADRAO = 115
MESES_NOMES = ("Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
               "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro")
DIAS_SEMANA_NOMES = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")


def carregar_sessoes_cinema():
    return _ler_lista_json(_arq_dados("cinema.json"))


def salvar_sessoes_cinema(sessoes):
    _gravar_lista_json(_arq_dados("cinema.json"), sorted(sessoes, key=lambda s: (s.get("data", ""), s.get("registrado_em", ""))))


def registrar_sessao_cinema(filme: dict, data_iso: str, cinema: str = "", preco=None, detalhes=None) -> dict:
    """Guarda uma ida ao cinema. Os detalhes do TMDB (se houver) trazem duração, gêneros e países."""
    detalhes = detalhes or {}
    generos = (
        [g["name"] for g in detalhes.get("genres", []) if isinstance(g, dict) and g.get("name")]
        or filme.get("generos")
        or [_GENEROS_POR_ID[gid] for gid in filme.get("genre_ids", []) if gid in _GENEROS_POR_ID]
    )
    sessao = {
        "sessao_id": uuid.uuid4().hex[:12],
        "id": filme.get("id"),
        "title": filme.get("title", ""),
        "original_title": filme.get("original_title", ""),
        "poster_path": filme.get("poster_path"),
        "release_date": filme.get("release_date", ""),
        "vote_average": filme.get("vote_average", 0),
        "generos": list(generos),
        "duracao": detalhes.get("runtime") or filme.get("duracao"),
        "paises": [c["iso_3166_1"] for c in detalhes.get("production_countries", []) if c.get("iso_3166_1")]
        or list(filme.get("paises") or []),
        "data": data_iso,
        "cinema": (cinema or "").strip(),
        "preco": preco,
        "registrado_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    salvar_sessoes_cinema(carregar_sessoes_cinema() + [sessao])
    return sessao


def atualizar_sessao_cinema(sessao_id: str, **campos) -> bool:
    sessoes = carregar_sessoes_cinema()
    alvo = next((s for s in sessoes if s.get("sessao_id") == sessao_id), None)
    if not alvo:
        return False
    alvo.update(campos)
    salvar_sessoes_cinema(sessoes)
    return True


def remover_sessao_cinema(sessao_id: str) -> bool:
    sessoes = carregar_sessoes_cinema()
    restantes = [s for s in sessoes if s.get("sessao_id") != sessao_id]
    if len(restantes) < len(sessoes):
        salvar_sessoes_cinema(restantes)
        return True
    return False


def anos_com_sessoes(sessoes=None) -> list:
    """Anos que têm alguma sessão, do mais recente ao mais antigo (o ano atual sempre aparece)."""
    sessoes = carregar_sessoes_cinema() if sessoes is None else sessoes
    anos = {date.today().year} | {partes_data_sessao(s.get("data"))[0] for s in sessoes} - {None}
    return sorted(anos, reverse=True)


def montar_data_sessao(ano: int, mes=None, dia=None) -> str:
    """Data da sessão, completa ou parcial: '2026-03-15', '2026-03' (sem o dia) ou '2026' (não lembra a data).

    Levanta ValueError com a mensagem para a pessoa se a data não existir ou ainda não tiver chegado.
    """
    hoje = date.today()
    if dia and not mes:
        raise ValueError("Escolha o mês para usar o dia.")
    if dia:
        try:
            completa = date(ano, mes, dia)
        except ValueError:
            raise ValueError(f"O dia {dia} não existe em {MESES_NOMES[mes - 1].lower()} de {ano}.") from None
        if completa > hoje:
            raise ValueError("Essa data ainda não chegou. Registre depois de assistir 🙂")
        return completa.isoformat()
    if mes:
        if (ano, mes) > (hoje.year, hoje.month):
            raise ValueError("Esse mês ainda não chegou. Registre depois de assistir 🙂")
        return f"{ano:04d}-{mes:02d}"
    if ano > hoje.year:
        raise ValueError("Esse ano ainda não chegou.")
    return f"{ano:04d}"


def partes_data_sessao(data) -> tuple:
    """(ano, mês ou None, dia ou None) de uma data de sessão completa ou parcial."""
    partes = [int(p) for p in str(data or "").split("-") if p.isdigit()][:3]
    return tuple(partes + [None] * (3 - len(partes)))


def formatar_data_sessao(data) -> str:
    ano, mes, dia = partes_data_sessao(data)
    if dia:
        return f"{dia:02d}/{mes:02d}/{ano}"
    if mes:
        return f"{MESES_NOMES[mes - 1]} de {ano}"
    return f"{ano} (sem data)" if ano else "—"


def ler_preco(texto: str):
    """'25', '25,50' ou 'R$ 25,50' viram float; vazio vira None. Levanta ValueError se inválido."""
    limpo = (texto or "").replace("R$", "").replace(" ", "").strip()
    if not limpo:
        return None
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    valor = float(limpo)
    if valor < 0 or valor > 10000:
        raise ValueError(texto)
    return round(valor, 2)


def formatar_reais(valor) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def resumo_cinema(ano: int, sessoes=None, favoritos=None) -> dict:
    """Estatísticas das idas ao cinema de um ano. Tudo conta por ida: ver um filme 2x conta 2x (horas, gêneros...).

    A data pode ser parcial: sessões sem mês ficam fora do gráfico mês a mês, e sem dia, fora do dia da semana.
    """
    sessoes = carregar_sessoes_cinema() if sessoes is None else sessoes
    favoritos = carregar_favoritos() if favoritos is None else favoritos
    do_ano = sorted(
        (s for s in sessoes if partes_data_sessao(s.get("data"))[0] == ano),
        key=lambda s: (s.get("data", ""), s.get("registrado_em", "")),
    )

    por_filme = {}
    meses, dias = [0] * 12, [0] * 7
    cinemas = Counter()
    for s in do_ano:
        por_filme.setdefault(s.get("id"), []).append(s)
        _, mes, dia = partes_data_sessao(s["data"])
        if mes:
            meses[mes - 1] += 1
        if dia:
            dias[date(ano, mes, dia).weekday()] += 1
        if s.get("cinema"):
            cinemas[s["cinema"].strip()] += 1
    filmes = [v[-1] for v in por_filme.values()]
    com_mes = [s for s in do_ano if partes_data_sessao(s["data"])[1]]

    generos = Counter(g for s in do_ano for g in (s.get("generos") or []))
    precos = [s["preco"] for s in do_ano if isinstance(s.get("preco"), (int, float))]
    reprises = sorted(((v[-1], len(v)) for v in por_filme.values() if len(v) >= 2), key=lambda x: (-x[1], x[0].get("title", "")))
    notas = {f.get("id"): f["nota_pessoal"] for f in favoritos if f.get("nota_pessoal") is not None}
    com_nota = [(f, notas[f.get("id")]) for f in filmes if f.get("id") in notas]
    com_duracao = [f for f in filmes if f.get("duracao")]

    return {
        "ano": ano,
        "sessoes": do_ano,
        "total": len(do_ano),
        "filmes": len(por_filme),
        "minutos": sum(s.get("duracao") or DURACAO_FILME_PADRAO for s in do_ano),
        "sem_duracao": sum(1 for s in do_ano if not s.get("duracao")),
        "generos": generos.most_common(),
        "meses": meses,
        "sem_mes": len(do_ano) - len(com_mes),
        "dias_semana": dias,
        "cinemas": cinemas.most_common(),
        "gasto": round(sum(precos), 2),
        "qtd_precos": len(precos),
        "reprises": reprises,
        "lancamentos": sum(1 for s in do_ano if (s.get("release_date") or "")[:4] == str(ano)),
        "mais_longo": max(com_duracao, key=lambda f: f["duracao"]) if com_duracao else None,
        "melhor_nota": max(com_nota, key=lambda x: x[1]) if com_nota else None,
        "primeiro": com_mes[0] if com_mes else None,
        "ultimo": com_mes[-1] if com_mes else None,
    }


def destaque_cinema(r: dict):
    """(sessão, rótulo) do filme que representa o ano: o mais revisto, senão a maior nota, senão o mais recente."""
    if r["reprises"]:
        filme, vezes = r["reprises"][0]
        return filme, f"MAIS REVISTO • {vezes}X NO CINEMA"
    if r["melhor_nota"]:
        filme, nota = r["melhor_nota"]
        return filme, f"MAIOR NOTA • ★ {nota:.1f}".replace(".", ",")
    if r["ultimo"]:
        return r["ultimo"], "ÚLTIMO DO ANO"
    if r["sessoes"]:
        return r["sessoes"][-1], f"NO CINEMA EM {r['ano']}"
    return None, ""


def montar_backup_completo() -> dict:
    return {
        "app": "TMDB Buscador",
        "versao": 2,
        "criado_em": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "filmes": carregar_favoritos(),
        "series": carregar_series(),
        "lembretes": carregar_lembretes(),
        "cinema": carregar_sessoes_cinema(),
    }


def extrair_filmes_backup(dados):
    """Aceita o backup antigo (lista de filmes) e o novo (dicionário com filmes, séries e lembretes)."""
    if isinstance(dados, list):
        return dados
    if isinstance(dados, dict) and isinstance(dados.get("filmes"), list):
        return dados["filmes"]
    return None


def importar_extras_backup(dados, substituir: bool = False) -> int:
    """Importa séries, lembretes e idas ao cinema de um backup completo. Retorna quantas séries entraram."""
    if not isinstance(dados, dict):
        return 0
    novas = 0
    for chave, campo_id, carregar, salvar in (
        ("series", "id", carregar_series, salvar_series),
        ("lembretes", "id", carregar_lembretes, salvar_lembretes),
        ("cinema", "sessao_id", carregar_sessoes_cinema, salvar_sessoes_cinema),
    ):
        if chave not in dados:
            continue  # backup antigo, sem essa parte: não apaga o que já existe
        itens = [i for i in (dados.get(chave) or []) if isinstance(i, dict) and i.get(campo_id)]
        if substituir:
            salvar(itens)
            adicionados = len(itens)
        else:
            atuais = carregar()
            ids = {i.get(campo_id) for i in atuais}
            extras = [i for i in itens if i[campo_id] not in ids]
            if extras:
                salvar(atuais + extras)
            adicionados = len(extras)
        if chave == "series":
            novas = adicionados
    return novas


DADOS_INICIAIS = SCRIPT_DIR / "dados_iniciais.json"


def importar_dados_iniciais():
    """No celular, junta com os dados do aparelho o backup do PC que veio dentro do APK (dados_iniciais.json).

    Só junta (nunca apaga nem substitui) e só uma vez por pacote. No PC, onde os dados já são esses, não faz nada.
    Retorna (filmes novos, idas ao cinema novas) ou None se não importou.
    """
    if SCRIPT_DIR.resolve() == APP_DIR.resolve() or not DADOS_INICIAIS.exists():
        return None
    try:
        dados = json.loads(DADOS_INICIAIS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    marca = dados.get("criado_em") if isinstance(dados, dict) else None
    if not marca or carregar_config_app().get("dados_iniciais_importados") == marca:
        return None
    criar_backup_automatico()  # cópia do estado do aparelho antes de juntar
    sessoes_antes = len(carregar_sessoes_cinema())
    filmes_novos, _ = importar_favoritos_json(extrair_filmes_backup(dados) or [])
    importar_extras_backup(dados)
    cfg = carregar_config_app()
    cfg["dados_iniciais_importados"] = marca
    salvar_config_app(cfg)
    return filmes_novos, len(carregar_sessoes_cinema()) - sessoes_antes


def criar_backup_automatico():
    """Guarda uma cópia por dia no aparelho (protege contra importação errada ou arquivo corrompido)."""
    if not carregar_favoritos() and not carregar_series() and not carregar_sessoes_cinema():
        return
    try:
        _arq_dados("backups").mkdir(parents=True, exist_ok=True)
        arq = _arq_dados("backups") / f"backup_{date.today():%Y-%m-%d}.json"
        if not arq.exists():
            arq.write_text(json.dumps(montar_backup_completo(), ensure_ascii=False, indent=2), encoding="utf-8")
        for antigo in sorted(_arq_dados("backups").glob("backup_*.json"))[:-BACKUP_MAX_COPIAS]:
            antigo.unlink(missing_ok=True)
    except OSError:
        pass


def listar_backups_automaticos() -> list:
    if not _arq_dados("backups").exists():
        return []
    return sorted(_arq_dados("backups").glob("backup_*.json"), reverse=True)


def dias_desde_backup_externo():
    """Dias desde a última exportação do backup JSON (None se nunca foi feita)."""
    ultimo = carregar_config_app().get("ultimo_backup_externo")
    try:
        return (date.today() - date.fromisoformat(ultimo)).days
    except (TypeError, ValueError):
        return None


def registrar_backup_externo():
    cfg = carregar_config_app()
    cfg["ultimo_backup_externo"] = date.today().isoformat()
    salvar_config_app(cfg)


def gerar_csv_favoritos(favoritos) -> bytes:
    sio = StringIO()
    w = csv.writer(sio, delimiter=";")
    w.writerow(
        ["Título", "Título original", "Ano", "Nota TMDB", "Sua nota", "Assistido", "Gêneros", "Etiquetas", "Comentário"]
    )
    for fm in favoritos:
        nota_p = fm.get("nota_pessoal")
        w.writerow(
            [
                fm.get("title", ""),
                fm.get("original_title", ""),
                (fm.get("release_date") or "")[:4],
                f"{fm.get('vote_average', 0):.1f}".replace(".", ","),
                f"{nota_p:.1f}".replace(".", ",") if nota_p is not None else "",
                "Sim" if fm.get("assistido") else "Não",
                ", ".join(fm.get("generos", [])),
                ", ".join(fm.get("etiquetas", [])),
                fm.get("comentario_pessoal", ""),
            ]
        )
    return sio.getvalue().encode("utf-8-sig")


def obter_todas_etiquetas():
    """Retorna todas as etiquetas únicas cadastradas nos favoritos em ordem alfabética."""
    tags = {t for f in carregar_favoritos() for t in f.get("etiquetas", []) if t}
    return sorted(tags, key=str.lower)


def renomear_etiqueta(antiga: str, nova):
    """Renomeia uma etiqueta (lista) em todos os filmes; com nova=None, apaga a lista."""
    favoritos = carregar_favoritos()
    for f in favoritos:
        tags = f.get("etiquetas") or []
        if antiga in tags:
            novas = [nova if t == antiga else t for t in tags if nova or t != antiga]
            f["etiquetas"] = list(dict.fromkeys(t for t in novas if t))
            if not f["etiquetas"]:
                f.pop("etiquetas")
    salvar_favoritos(favoritos)


def ordenar_favoritos(favoritos, criterio="data_adicao", reverso=False):
    """Ordena a lista de favoritos pelo critério especificado."""
    chaves = {
        "alfabetico": (lambda f: f.get("title", "").lower(), reverso),
        "nota_tmdb": (lambda f: f.get("vote_average", 0), not reverso),
        "nota_pessoal": (lambda f: f.get("nota_pessoal") if f.get("nota_pessoal") is not None else -1, not reverso),
        "data_lancamento": (lambda f: f.get("release_date", ""), not reverso),
    }
    if criterio in chaves:
        key_fn, rev = chaves[criterio]
        return sorted(favoritos, key=key_fn, reverse=rev)
    return list(reversed(favoritos)) if reverso else list(favoritos)


# --- Utilitários e Lógica de Busca na API TMDB ---

def formatar_duracao(minutos):
    if not minutos:
        return "Não informado"
    h, m = divmod(minutos, 60)
    return f"{h}h {m}min" if (h and m) else (f"{h}h" if h else f"{m}min")


def formatar_moeda_usd(valor):
    """Formata um valor em dólares de forma compacta (ex: US$ 120.5M)."""
    if not valor or valor <= 0:
        return None
    if valor >= 1_000_000_000:
        return f"US$ {valor / 1_000_000_000:.2f}B"
    if valor >= 1_000_000:
        return f"US$ {valor / 1_000_000:.1f}M"
    if valor >= 1_000:
        return f"US$ {valor / 1_000:.0f}K"
    return f"US$ {valor}"


def extrair_classificacao_br(release_dates_data):
    """Extrai a classificação indicativa no Brasil (ou EUA como fallback) e sua cor."""
    resultados = (release_dates_data or {}).get("results", [])
    for pais in ("BR", "US"):
        bloco = next((r for r in resultados if r.get("iso_3166_1") == pais), None)
        if not bloco:
            continue
        for item in bloco.get("release_dates", []):
            cert = (item.get("certification") or "").strip()
            if cert:
                cores = {
                    "L": "#22c55e", "LIVRE": "#22c55e", "G": "#22c55e",
                    "10": "#38bdf8", "PG": "#38bdf8",
                    "12": "#eab308", "PG-13": "#eab308",
                    "14": "#f97316",
                    "16": "#ef4444", "R": "#ef4444",
                    "18": "#9333ea", "NC-17": "#9333ea",
                }
                cor = cores.get(cert.upper(), COR_BORDA)
                rotulo = "L" if cert.upper() == "LIVRE" else cert
                return (rotulo if pais == "BR" else f"{rotulo} (EUA)"), cor
    return None, COR_BORDA


def extrair_url_trailer(videos_pt, videos_en=None):
    """Encontra a melhor URL de trailer no YouTube (priorizando pt-BR e depois en-US)."""
    for lista in (videos_pt or [], videos_en or []):
        yt = [v for v in lista if v.get("site") == "YouTube" and v.get("key")]
        for cond in (
            lambda v: v.get("type") == "Trailer" and v.get("official"),
            lambda v: v.get("type") == "Trailer",
            lambda v: True,
        ):
            achado = next((v for v in yt if cond(v)), None)
            if achado:
                return f"https://www.youtube.com/watch?v={achado['key']}"
    return None


def extrair_onde_assistir_br(watch_data):
    """Extrai informações de onde assistir no Brasil a partir de watch/providers."""
    br = (watch_data or {}).get("results", {}).get("BR", {})
    if not br:
        return "Indisponível em streaming no Brasil", None

    link = br.get("link")
    categorias = [
        ("📺 ", br.get("flatrate") or [], 4),
        ("🆓 Grátis: ", (br.get("free") or []) + (br.get("ads") or []), 4),
        ("🛒 Aluguel/Compra: ", (br.get("rent") or []) + (br.get("buy") or []), 3),
    ]
    for prefixo, itens, limite in categorias:
        nomes = list(dict.fromkeys(p.get("provider_name", "") for p in itens if p.get("provider_name")))
        if nomes:
            return prefixo + ", ".join(nomes[:limite]), link
    return "Indisponível em streaming no Brasil", None


def data_estreia_br_iso(detalhes):
    """Data de estreia nos cinemas do Brasil (aaaa-mm-dd), com fallback para a data mundial."""
    blocos = (detalhes.get("release_dates") or {}).get("results", [])
    br = next((b for b in blocos if b.get("iso_3166_1") == "BR"), None)
    datas = []
    if br:
        rels = br.get("release_dates", [])
        datas = (
            [r.get("release_date", "")[:10] for r in rels if r.get("type") in (2, 3)]
            or [r.get("release_date", "")[:10] for r in rels]
        )
    datas = sorted(d for d in datas if d)
    return (datas[0] if datas else (detalhes.get("release_date") or ""))[:10]


def formatar_data_br(iso, padrao="—"):
    try:
        return datetime.strptime((iso or "")[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return padrao


def extrair_estreia_br(detalhes):
    """Data de estreia nos cinemas do Brasil (dd/mm/aaaa), com fallback para a data mundial."""
    return formatar_data_br(data_estreia_br_iso(detalhes))


STREAMINGS_BR = [
    ("8", "🔴 Netflix", "#e50914"),
    ("119", "🔵 Prime Video", "#00a8e1"),
    ("337", "🏰 Disney+", "#1d4ed8"),
    ("1899", "🟣 Max", "#7e22ce"),
    ("307", "🟠 Globoplay", "#ea580c"),
    ("350", "🍎 Apple TV+", "#4b5563"),
    ("531", "⛰️ Paramount+", "#0284c7"),
]


def meus_streamings() -> set:
    return set(carregar_config_app().get("meus_streamings") or [])


def salvar_meus_streamings(ids):
    cfg = carregar_config_app()
    cfg["meus_streamings"] = sorted(set(ids))
    salvar_config_app(cfg)


def provedores_assinatura_br_ids(watch_data) -> dict:
    """{id do streaming: nome} das assinaturas (ou grátis) que têm o título no Brasil."""
    br = (watch_data or {}).get("results", {}).get("BR", {})
    itens = (br.get("flatrate") or []) + (br.get("free") or []) + (br.get("ads") or [])
    return {str(p["provider_id"]): p.get("provider_name", "") for p in itens if p.get("provider_id")}


def provedores_assinatura_br(watch_data):
    """Nomes dos streamings por assinatura (ou grátis) que têm o título no Brasil."""
    br = (watch_data or {}).get("results", {}).get("BR", {})
    itens = (br.get("flatrate") or []) + (br.get("free") or []) + (br.get("ads") or [])
    return list(dict.fromkeys(p.get("provider_name", "") for p in itens if p.get("provider_name")))


def _filtrar_filmes(filmes, ano=None, nota_min=None, genero_id=None):
    """Aplica filtros locais de ano, nota mínima e gênero sobre uma lista de filmes."""
    res = filmes
    if ano is not None:
        res = [f for f in res if f.get("release_date", "").startswith(str(ano))]
    if nota_min is not None:
        res = [f for f in res if f.get("vote_average", 0) >= nota_min]
    if genero_id is not None:
        res = [f for f in res if genero_id in f.get("genre_ids", [])]
    return res


CACHE_DIR = APP_DIR / "cache"
CACHE_API_TTL = 30 * 60
CACHE_API_MAX_DIAS = 14
CACHE_IMG_MAX = 800
_cache_api_memoria = {}


def _chave_cache(*partes) -> str:
    return hashlib.sha1("|".join(map(str, partes)).encode("utf-8")).hexdigest()


def _ler_cache_api(chave: str):
    """(idade em segundos, texto JSON) da resposta guardada, ou None."""
    if chave in _cache_api_memoria:
        salvo_em, texto = _cache_api_memoria[chave]
        return time.time() - salvo_em, texto
    arq = CACHE_DIR / "api" / f"{chave}.json"
    try:
        texto = arq.read_text(encoding="utf-8")
        salvo_em = arq.stat().st_mtime
    except OSError:
        return None
    _cache_api_memoria[chave] = (salvo_em, texto)
    return time.time() - salvo_em, texto


def _gravar_cache_api(chave: str, texto: str):
    _cache_api_memoria[chave] = (time.time(), texto)
    try:
        (CACHE_DIR / "api").mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / "api" / f"{chave}.json").write_text(texto, encoding="utf-8")
    except OSError:
        pass


def _api_get(path, params=None, fresco=False):
    """GET na API do TMDB com cache: respostas recentes saem do aparelho, e sem internet usa a última cópia salva.

    O JSON é sempre lido de novo do texto guardado, então quem chama pode alterar o resultado à vontade.
    """
    p = {"api_key": api_key(), "language": LANGUAGE}
    if params:
        p.update(params)
    chave = _chave_cache(path, sorted((k, str(v)) for k, v in p.items() if k != "api_key"))
    salvo = _ler_cache_api(chave)
    if salvo and not fresco and salvo[0] < CACHE_API_TTL:
        return json.loads(salvo[1])
    try:
        resp = requests.get(f"{BASE_URL}{path}", params=p, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        texto = resp.text
        dados = json.loads(texto)
    except requests.RequestException as erro:
        status = erro.response.status_code if getattr(erro, "response", None) is not None else 0
        # Chave inválida ou item inexistente não é "falta de internet": aí o erro sobe normalmente
        if not salvo or (isinstance(erro, requests.HTTPError) and status not in (429,) and status < 500):
            raise
        if ESTADO.ao_offline:
            ESTADO.ao_offline()
        return json.loads(salvo[1])
    _gravar_cache_api(chave, texto)
    return dados


def limpar_cache():
    """Apaga respostas antigas da API e mantém só as imagens mais recentes."""
    try:
        limite = time.time() - CACHE_API_MAX_DIAS * 86400
        for arq in (CACHE_DIR / "api").glob("*.json"):
            if arq.stat().st_mtime < limite:
                arq.unlink(missing_ok=True)
        imagens = sorted((CACHE_DIR / "img").glob("*"), key=lambda a: a.stat().st_mtime, reverse=True)
        for arq in imagens[CACHE_IMG_MAX:]:
            arq.unlink(missing_ok=True)
    except OSError:
        pass


def buscar_recomendacoes(favoritos, limite_base=6, limite=20):
    """Gera recomendações personalizadas cruzando as recomendações do TMDB
    dos seus favoritos mais bem avaliados."""
    ids_fav = {f.get("id") for f in favoritos}
    base = sorted(
        favoritos,
        key=lambda f: (f.get("nota_pessoal") or 0, f.get("assistido", False), f.get("vote_average", 0)),
        reverse=True,
    )[:limite_base]
    pontos, filmes, erro, sucesso = {}, {}, None, False
    for fav in base:
        try:
            recs = _api_get(f"/movie/{fav['id']}/recommendations").get("results", [])
            sucesso = True
        except requests.RequestException as e:
            erro = e
            continue
        peso = 1 + (fav.get("nota_pessoal") or 0) / 10
        for f in recs:
            fid = f.get("id")
            if fid not in ids_fav:
                pontos[fid] = pontos.get(fid, 0) + peso
                filmes[fid] = f
    if not sucesso and erro:
        raise erro
    ordem = sorted(pontos, key=lambda i: (pontos[i], filmes[i].get("vote_average", 0)), reverse=True)
    return [filmes[i] for i in ordem[:limite]]


def buscar_por_pessoa(query_pessoa):
    """Busca filmes por diretor ou ator."""
    resultados = _api_get("/search/person", {"query": query_pessoa}).get("results", [])
    if not resultados:
        return []
    return _api_get("/discover/movie", {"with_people": resultados[0]["id"]}).get("results", [])


def buscar_conexao_dupla(nome1: str, nome2: str) -> tuple[str, str, list]:
    """Encontra todos os filmes em que duas pessoas (atores/diretores) trabalharam juntas."""
    res1 = _api_get("/search/person", {"query": nome1}).get("results", [])
    res2 = _api_get("/search/person", {"query": nome2}).get("results", [])
    if not res1 or not res2:
        return nome1, nome2, []

    p1, p2 = res1[0], res2[0]
    n1 = p1.get("name", nome1)
    n2 = p2.get("name", nome2)

    cred1 = _api_get(f"/person/{p1['id']}/movie_credits")
    cred2 = _api_get(f"/person/{p2['id']}/movie_credits")

    def _mapa_filmes(cred):
        m = {}
        for item in (cred.get("cast") or []) + (cred.get("crew") or []):
            fid = item.get("id")
            if fid and item.get("title"):
                m[fid] = item
        return m

    m1 = _mapa_filmes(cred1)
    m2 = _mapa_filmes(cred2)
    comuns = [m1[fid] for fid in m1 if fid in m2]
    comuns.sort(key=lambda f: (f.get("popularity", 0), f.get("vote_average", 0)), reverse=True)
    return n1, n2, comuns


def obter_generos():
    return _api_get("/genre/movie/list").get("genres", [])


def verificar_lembretes():
    """Confere estreias, chegadas ao streaming e episódios novos. Retorna a lista de avisos."""
    hoje = date.today().isoformat()
    avisos = []

    # As consultas à API demoram: as mudanças são aplicadas por id sobre uma leitura nova do arquivo,
    # para não apagar o que o usuário marcar enquanto a verificação roda.
    mudancas = {}
    for lb in carregar_lembretes():
        titulo = lb.get("title") or "Filme"
        estreia = lb.get("estreia_br") or ""
        if lb.get("avisar_estreia") and estreia and estreia <= hoje:
            texto = "estreia hoje nos cinemas!" if estreia == hoje else f"estreou nos cinemas em {formatar_data_br(estreia)}."
            avisos.append({"emoji": "🍿", "texto": f"{titulo} {texto}", "filme": lb})
            mudancas.setdefault(lb["id"], {})["avisar_estreia"] = False
        if lb.get("avisar_streaming"):
            try:
                nomes = provedores_assinatura_br(_api_get(f"/movie/{lb['id']}/watch/providers", fresco=True))
            except requests.RequestException:
                continue
            if nomes:
                avisos.append({"emoji": "📺", "texto": f"{titulo} chegou no {', '.join(nomes[:2])}!", "filme": lb})
                mudancas.setdefault(lb["id"], {})["avisar_streaming"] = False
    if mudancas:
        lembretes = carregar_lembretes()
        for lb in lembretes:
            lb.update(mudancas.get(lb.get("id"), {}))
        salvar_lembretes([lb for lb in lembretes if lb.get("avisar_estreia") or lb.get("avisar_streaming")])

    mudancas = {}
    for serie in carregar_series():
        if serie.get("status_tmdb") in ("Ended", "Canceled"):
            continue
        try:
            det = _api_get(f"/tv/{serie['id']}", fresco=True)
        except requests.RequestException:
            continue
        campos = {"status_tmdb": det.get("status")}
        ult = det.get("last_episode_to_air") or {}
        if ult.get("id") and (ult.get("air_date") or "") <= hoje and ult["id"] != serie.get("ultimo_ep_id"):
            if serie.get("ultimo_ep_id") is not None:
                avisos.append(
                    {
                        "emoji": "🆕",
                        "texto": f"Episódio novo de {serie.get('name', 'Série')}: "
                        f"T{ult.get('season_number')}E{ult.get('episode_number')} – {ult.get('name') or ''}".rstrip(" –"),
                        "serie": serie,
                    }
                )
            campos["ultimo_ep_id"] = ult["id"]
        prox = det.get("next_episode_to_air") or {}
        campos["proximo_ep"] = (
            {"temporada": prox.get("season_number"), "episodio": prox.get("episode_number"), "data": prox.get("air_date")}
            if prox.get("air_date")
            else None
        )
        mudancas[serie["id"]] = campos
    if mudancas:
        series = carregar_series()
        for serie in series:
            serie.update(mudancas.get(serie.get("id"), {}))
        salvar_series(series)
    return avisos


# Especiais sazonais: (início mm-dd, fim mm-dd). Intervalos que viram o ano funcionam (ex: 12-27 a 01-06).
ESPECIAIS_SAZONAIS = [
    {"id": "verao", "emoji": "🏖️", "titulo": "Férias de Verão", "inicio": "01-07", "fim": "01-31",
     "cor": "#0ea5e9", "params": {"with_genres": "12"}},
    {"id": "oscar", "emoji": "🏆", "titulo": "Temporada do Oscar", "inicio": "02-01", "fim": "03-20",
     "cor": "#ca8a04", "ano_anterior": True,
     "params": {"sort_by": "vote_average.desc", "vote_count.gte": 500, "without_genres": "16"}},
    {"id": "maes", "emoji": "💐", "titulo": "Dia das Mães", "inicio": "05-01", "fim": "05-14",
     "cor": "#db2777", "palavras_chave": ["mother daughter relationship", "mother son relationship"],
     "params": {"without_genres": "27"}, "sem_palavra_chave": {"with_genres": "18"}},
    {"id": "namorados", "emoji": "💘", "titulo": "Dia dos Namorados", "inicio": "06-01", "fim": "06-12",
     "cor": "#e11d48", "params": {"with_genres": "10749"}},
    {"id": "julho", "emoji": "🎒", "titulo": "Férias de Julho", "inicio": "07-01", "fim": "07-31",
     "cor": "#16a34a", "params": {"with_genres": "16|10751"}},
    {"id": "pais", "emoji": "👨‍👧", "titulo": "Dia dos Pais", "inicio": "08-01", "fim": "08-14",
     "cor": "#2563eb", "palavras_chave": ["father son relationship", "father daughter relationship"],
     "params": {"without_genres": "27"}, "sem_palavra_chave": {"with_genres": "18"}},
    {"id": "criancas", "emoji": "🧸", "titulo": "Dia das Crianças", "inicio": "10-01", "fim": "10-12",
     "cor": "#f59e0b", "params": {"with_genres": "10751"}},
    {"id": "halloween", "emoji": "🎃", "titulo": "Especial de Halloween", "inicio": "10-13", "fim": "11-02",
     "cor": "#ea580c", "params": {"with_genres": "27"}},
    {"id": "nacional", "emoji": "🇧🇷", "titulo": "Mês do Cinema Brasileiro", "inicio": "11-03", "fim": "11-30",
     "cor": "#15803d", "params": {"with_origin_country": "BR", "vote_count.gte": 20}},
    {"id": "natal", "emoji": "🎄", "titulo": "Especial de Natal", "inicio": "12-01", "fim": "12-26",
     "cor": "#b91c1c", "palavras_chave": ["christmas"],
     "params": {"without_genres": "27"}, "sem_palavra_chave": {"with_genres": "10751"}},
    {"id": "retrospectiva", "emoji": "🎆", "titulo": "Retrospectiva do Ano", "inicio": "12-27", "fim": "01-06",
     "cor": "#7c3aed", "ano_corrente_dezembro": True,
     "params": {"sort_by": "vote_average.desc", "vote_count.gte": 200}},
]

_PALAVRAS_CHAVE_CACHE = {}


def especial_ativo(hoje=None):
    md = (hoje or date.today()).strftime("%m-%d")
    for esp in ESPECIAIS_SAZONAIS:
        if esp["inicio"] <= esp["fim"]:
            if esp["inicio"] <= md <= esp["fim"]:
                return esp
        elif md >= esp["inicio"] or md <= esp["fim"]:
            return esp
    return None


def parametros_especial(esp, hoje=None):
    """Monta os parâmetros do /discover/movie para um especial sazonal."""
    hoje = hoje or date.today()
    params = {"sort_by": "popularity.desc", "vote_count.gte": 100, "region": "BR", **esp["params"]}
    if esp.get("ano_anterior"):
        params["primary_release_year"] = hoje.year - 1
    if esp.get("ano_corrente_dezembro"):
        params["primary_release_year"] = hoje.year if hoje.month == 12 else hoje.year - 1
    termos = esp.get("palavras_chave") or []
    for termo in termos:
        if termo not in _PALAVRAS_CHAVE_CACHE:
            achados = _api_get("/search/keyword", {"query": termo}).get("results", [])
            exato = next((k for k in achados if (k.get("name") or "").lower() == termo), None)
            _PALAVRAS_CHAVE_CACHE[termo] = (exato or (achados[0] if achados else {})).get("id")
    ids = [str(_PALAVRAS_CHAVE_CACHE[t]) for t in termos if _PALAVRAS_CHAVE_CACHE.get(t)]
    if ids:
        params["with_keywords"] = "|".join(ids)
        params["vote_count.gte"] = 30
    elif termos:
        params.update(esp.get("sem_palavra_chave") or {})
    return params


# --- Geração de Imagens PNG (Ingresso 1080x1920 e Card Top 4 1080x1920) ---

DIAS_SEMANA = ("SEG", "TER", "QUA", "QUI", "SEX", "SÁB", "DOM")
_FONTES_DIR = SCRIPT_DIR / "fonts"
_FONTES_SISTEMA = {
    "titulo": (
        "NotoSans-Black.ttf",
        "seguibl.ttf",
        "segoeuib.ttf",
        "arialbd.ttf",
        "/system/fonts/Roboto-Black.ttf",
        "/system/fonts/Roboto-Bold.ttf",
        "DejaVuSans-Bold.ttf",
    ),
    "negrito": (
        "NotoSans-Bold.ttf",
        "segoeuib.ttf",
        "arialbd.ttf",
        "/system/fonts/Roboto-Bold.ttf",
        "DejaVuSans-Bold.ttf",
    ),
    "normal": (
        "NotoSans-Regular.ttf",
        "segoeui.ttf",
        "arial.ttf",
        "/system/fonts/Roboto-Regular.ttf",
        "DejaVuSans.ttf",
    ),
    "mono": (
        "NotoSansMono-Bold.ttf",
        "consolab.ttf",
        "courbd.ttf",
        "/system/fonts/DroidSansMono.ttf",
        "DejaVuSansMono-Bold.ttf",
    ),
}


@lru_cache(maxsize=128)
def _fonte(estilo, tamanho):
    """Carrega uma fonte empacotada no app (fonts/) ou do sistema com fallback seguro."""
    for nome in _FONTES_SISTEMA[estilo]:
        for pasta in (_FONTES_DIR, APP_DIR / "fonts"):
            candidato = pasta / Path(nome).name
            try:
                if candidato.is_file():
                    return ImageFont.truetype(str(candidato), tamanho)
            except OSError:
                continue
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    return ImageFont.load_default(size=tamanho)


def _quebrar_texto(draw, texto, fonte, largura):
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = f"{atual} {palavra}".strip()
        if draw.textlength(teste, font=fonte) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def _ajustar_bloco(draw, texto, estilo, largura, altura, maior, menor, max_linhas=None, entrelinha=1.3):
    for tam in range(maior, menor - 1, -1):
        fonte = _fonte(estilo, tam)
        linhas = _quebrar_texto(draw, texto, fonte, largura)
        lh = int(tam * entrelinha)
        if (max_linhas is None or len(linhas) <= max_linhas) and len(linhas) * lh <= altura:
            return fonte, linhas, lh
    fonte, lh = _fonte(estilo, menor), int(menor * entrelinha)
    linhas = _quebrar_texto(draw, texto, fonte, largura)
    linhas = linhas[: max(1, min(max_linhas or len(linhas), altura // lh))]
    while len(linhas[-1]) > 1 and draw.textlength(linhas[-1] + "…", font=fonte) > largura:
        linhas[-1] = linhas[-1][:-1]
    linhas[-1] = linhas[-1].rstrip(" ,.;") + "…"
    return fonte, linhas, lh


def _ajustar_linha(draw, texto, estilo, largura, maior, menor):
    for tam in range(maior, menor - 1, -1):
        fonte = _fonte(estilo, tam)
        if draw.textlength(texto, font=fonte) <= largura:
            return fonte, texto
    fonte = _fonte(estilo, menor)
    while len(texto) > 1 and draw.textlength(texto + "…", font=fonte) > largura:
        texto = texto[:-1]
    return fonte, texto + "…"


def _desenhar_texto(d, xy, texto, **kwargs):
    """d.text() que desenha a ★ como polígono: as fontes empacotadas não têm esse símbolo (sairia um quadrado vazio)."""
    if "★" not in texto:
        d.text(xy, texto, **kwargs)
        return
    fonte = kwargs["font"]
    espaco = d.textlength(" ", font=fonte) or 1
    vazio = " " * max(1, round(fonte.size * 0.95 / espaco))
    partes = texto.split("★")
    texto_sub = vazio.join(partes)
    d.text(xy, texto_sub, **kwargs)
    ancora = kwargs.get("anchor") or "la"
    x0 = d.textbbox(xy, texto_sub, font=fonte, anchor=ancora)[0]
    _, topo, _, base = d.textbbox(xy, "0", font=fonte, anchor=ancora)
    cy = (topo + base) / 2
    for i in range(1, len(partes)):
        cx = x0 + d.textlength(vazio.join(partes[:i]), font=fonte) + len(vazio) * espaco / 2
        d.polygon(_pontos_estrela(cx, cy, fonte.size * 0.42), fill=kwargs.get("fill"))


def _pontos_estrela(cx, cy, raio):
    pontos = []
    for k in range(10):
        r = raio if k % 2 == 0 else raio * 0.45
        ang = math.radians(-90 + k * 36)
        pontos.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pontos


def gerar_critica_png(filme: dict, poster_bytes=None):
    """Card 1080x1920 com a nota (em estrelas) e o comentário pessoal de um filme, para o Status."""
    W, H = 1080, 1920
    fundo = Image.new("RGB", (W, H), (13, 17, 23))
    poster = None
    if poster_bytes:
        try:
            poster = Image.open(BytesIO(poster_bytes)).convert("RGB")
        except OSError:
            poster = None
    if poster:
        bg_blur = ImageOps.fit(poster, (W, H)).filter(ImageFilter.GaussianBlur(40))
        fundo = Image.blend(bg_blur, Image.new("RGB", (W, H), (10, 14, 20)), 0.7)
    d = ImageDraw.Draw(fundo)
    dourado = (240, 192, 64)

    d.rounded_rectangle((300, 70, 780, 120), 25, fill=(30, 27, 54), outline=(168, 85, 247), width=2)
    _desenhar_texto(d, (W // 2, 95), "MINHA CRÍTICA • TMDB BUSCADOR", font=_fonte("negrito", 22), fill=(192, 132, 252), anchor="mm")

    pw, ph = 440, 660
    px, py = (W - pw) // 2, 160
    d.rounded_rectangle((px - 5, py - 5, px + pw + 5, py + ph + 5), 26, fill=(22, 27, 34), outline=dourado, width=4)
    if poster:
        mascara = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 22, fill=255)
        fundo.paste(ImageOps.fit(poster, (pw, ph)), (px, py), mascara)
    else:
        d.rounded_rectangle((px, py, px + pw, py + ph), 22, fill=(33, 38, 45))

    f_tit, l_tit, lh_tit = _ajustar_bloco(d, filme.get("title", "Filme").upper(), "titulo", 920, 130, 54, 30, max_linhas=2, entrelinha=1.12)
    ty = 870
    for ln in l_tit:
        _desenhar_texto(d, (W // 2, ty), ln, font=f_tit, fill="white", anchor="ma")
        ty += lh_tit
    ano = (filme.get("release_date") or "")[:4]
    meta = "  •  ".join(x for x in (ano, ", ".join((filme.get("generos") or [])[:2])) if x)
    if meta:
        f_meta, t_meta = _ajustar_linha(d, meta, "normal", 900, 28, 20)
        _desenhar_texto(d, (W // 2, ty + 18), t_meta, font=f_meta, fill=(160, 174, 192), anchor="ma")

    nota = filme.get("nota_pessoal")
    y_est = 1135
    if nota is not None:
        meias = int(float(nota) + 0.5)  # nota 0-10 = meias estrelas de 0 a 5 (8,5 vira 4 estrelas e meia)
        raio, passo = 40, 100
        x0 = W // 2 - 2 * passo
        for i in range(5):
            cx = x0 + i * passo
            d.polygon(_pontos_estrela(cx, y_est, raio), fill=(55, 62, 72))
            if meias >= 2 * (i + 1):
                d.polygon(_pontos_estrela(cx, y_est, raio), fill=dourado)
            elif meias == 2 * i + 1:
                mascara = Image.new("L", (W, H), 0)
                ImageDraw.Draw(mascara).polygon(_pontos_estrela(cx, y_est, raio), fill=255)
                mascara.paste(0, (int(cx), 0, W, H))
                fundo.paste(Image.new("RGB", (W, H), dourado), (0, 0), mascara)
        _desenhar_texto(d, (W // 2, y_est + 82), f"{nota:.1f}/10".replace(".", ","), font=_fonte("titulo", 52), fill=dourado, anchor="mm")
    else:
        _desenhar_texto(d, (W // 2, y_est + 30), "SEM NOTA AINDA", font=_fonte("negrito", 34), fill=(160, 174, 192), anchor="mm")

    caixa = (85, 1270, W - 85, 1760)
    d.rounded_rectangle(caixa, 28, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    comentario = (filme.get("comentario_pessoal") or "").strip()
    citacao = (filme.get("citacao_favorita") or "").strip()
    texto = f"“{comentario}”" if comentario else "Sem comentário: a nota já diz tudo."
    altura_txt = 330 if citacao else 420
    f_c, l_c, lh_c = _ajustar_bloco(d, texto, "normal", caixa[2] - caixa[0] - 90, altura_txt, 46, 26, max_linhas=9)
    cy = caixa[1] + 45 + max(0, (altura_txt - len(l_c) * lh_c) // 2)
    for ln in l_c:
        _desenhar_texto(d, (W // 2, cy), ln, font=f_c, fill="white", anchor="ma")
        cy += lh_c
    if citacao:
        f_q, t_q = _ajustar_linha(d, f"FRASE FAVORITA: “{citacao}”", "negrito", caixa[2] - caixa[0] - 90, 26, 18)
        _desenhar_texto(d, (W // 2, caixa[3] - 55), t_q, font=f_q, fill=dourado, anchor="mm")

    _desenhar_texto(
        d,
        (W // 2, 1840),
        f"Avaliado em {datetime.now():%d/%m/%Y}  •  TMDB Buscador",
        font=_fonte("mono", 22),
        fill=(139, 148, 158),
        anchor="mm",
    )
    return fundo


def gerar_ingresso_png(info, poster_bytes=None):
    """Desenha um ingresso de cinema vertical (1080x1920, formato de status do WhatsApp)."""
    W, H = 1080, 1920
    tx, ty, tw, th = 70, 130, 940, 1690
    margem = 60
    larg = tw - 2 * margem
    papel, tinta, cinza = (246, 241, 231), (29, 29, 31), (112, 107, 99)

    poster = None
    if poster_bytes:
        try:
            poster = Image.open(BytesIO(poster_bytes)).convert("RGB")
        except OSError:
            poster = None

    destaque = (190, 30, 45)
    if poster:
        fundo = ImageOps.fit(poster, (W, H)).filter(ImageFilter.GaussianBlur(35))
        fundo = Image.blend(fundo, Image.new("RGB", (W, H), (0, 0, 0)), 0.55)
        media = poster.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        if isinstance(media, tuple):
            r, g, b = (int(c) for c in media[:3])
            if max(r, g, b) - min(r, g, b) < 55:
                amostra = poster.resize((6, 9), Image.Resampling.BOX)
                melhor_cor, melhor_sat = (r, g, b), max(r, g, b) - min(r, g, b)
                for px_cor in amostra.getdata():
                    pr, pg, pb = int(px_cor[0]), int(px_cor[1]), int(px_cor[2])
                    sat = max(pr, pg, pb) - min(pr, pg, pb)
                    if sat > melhor_sat and max(pr, pg, pb) >= 60:
                        melhor_cor, melhor_sat = (pr, pg, pb), sat
                r, g, b = melhor_cor
            if max(r, g, b) - min(r, g, b) >= 35:
                fator = min(1.0, 150 / max(r, g, b, 1))
                destaque = (int(r * fator), int(g * fator), int(b * fator))
    else:
        fundo = Image.new("RGB", (W, H), (13, 17, 23))

    ticket = Image.new("RGB", (tw, th), papel)
    d = ImageDraw.Draw(ticket)

    d.rectangle((0, 0, tw, 100), fill=destaque)
    _desenhar_texto(d, (44, 50), "INGRESSO • CINEMA", font=_fonte("negrito", 34), fill="white", anchor="lm")
    _desenhar_texto(d, (tw - 44, 50), f"Nº {info['numero']}", font=_fonte("mono", 32), fill="white", anchor="rm")

    campos = [
        (r, v)
        for r, v in (
            ("DATA", info.get("data")),
            ("HORÁRIO", info.get("hora")),
            ("DIRETOR", info.get("diretor")),
            ("ESTREIA NO BRASIL", info.get("estreia")),
            ("CINEMA", info.get("cinema")),
            ("SALA / ASSENTO", info.get("sala")),
            ("SUA NOTA", info.get("nota")),
        )
        if v
    ]
    linhas_info = (len(campos) + 1) // 2
    perf_y = th - (55 + linhas_info * 100 + 125)

    titulo = (info.get("titulo") or "").upper()
    f_tit, linhas_tit, lh_tit = _ajustar_bloco(
        d, titulo, "titulo", larg, 175, 76, 36, max_linhas=2, entrelinha=1.1
    )
    altura_tit = len(linhas_tit) * lh_tit
    altura_meta = 50 if info.get("meta") else 0

    sinopse = (info.get("sinopse") or "").strip() or "Sinopse não disponível."
    min_sinopse = max(170, min(380, int(len(sinopse) * 0.45)))
    ph = perf_y - 135 - 35 - altura_tit - altura_meta - 25 - 42 - min_sinopse - 35
    ph = max(390, min(660, ph))
    pw = ph * 2 // 3
    px, py = (tw - pw) // 2, 135
    if poster:
        mascara = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 22, fill=255)
        ticket.paste(ImageOps.fit(poster, (pw, ph)), (px, py), mascara)
    else:
        d.rounded_rectangle((px, py, px + pw, py + ph), 22, fill=(225, 219, 205))
        _desenhar_texto(d, (px + pw // 2, py + ph // 2), "SEM PÔSTER", font=_fonte("negrito", 34), fill=cinza, anchor="mm")

    y = py + ph + 35
    for linha in linhas_tit:
        _desenhar_texto(d, (tw // 2, y), linha, font=f_tit, fill=tinta, anchor="ma")
        y += lh_tit
    if info.get("meta"):
        f_meta, meta = _ajustar_linha(d, info["meta"], "normal", larg, 30, 20)
        _desenhar_texto(d, (tw // 2, y + 8), meta, font=f_meta, fill=cinza, anchor="ma")
        y += altura_meta

    y += 25
    _desenhar_texto(d, (margem, y), "SINOPSE", font=_fonte("negrito", 24), fill=destaque)
    y += 42
    box_h = perf_y - 35 - y
    f_sin, linhas_sin, lh_sin = _ajustar_bloco(d, sinopse, "normal", larg, box_h, 40, 20, entrelinha=1.35)
    y_txt = y + max(0, (box_h - len(linhas_sin) * lh_sin) // 2)
    for linha in linhas_sin:
        _desenhar_texto(d, (margem, y_txt), linha, font=f_sin, fill=tinta)
        y_txt += lh_sin

    for x in range(50, tw - 50, 30):
        d.line((x, perf_y, x + 16, perf_y), fill=(190, 182, 166), width=4)

    col_w = (larg - 40) // 2
    for i, (rotulo, valor) in enumerate(campos):
        x = margem + (i % 2) * (col_w + 40)
        yy = perf_y + 55 + (i // 2) * 100
        _desenhar_texto(d, (x, yy), rotulo, font=_fonte("negrito", 22), fill=cinza)
        f_val, val = _ajustar_linha(d, str(valor), "negrito", col_w, 38, 22)
        _desenhar_texto(d, (x, yy + 30), val, font=f_val, fill=tinta)

    rng = random.Random(info["numero"])
    bx = margem
    while bx < tw - margem:
        largura_barra = rng.choice((3, 3, 5, 7, 9))
        if rng.random() > 0.3:
            d.rectangle((bx, th - 115, min(bx + largura_barra, tw - margem), th - 62), fill=tinta)
        bx += largura_barra + 4
    _desenhar_texto(d, 
        (tw // 2, th - 32),
        f"TMDB BUSCADOR  •  {info['numero']}",
        font=_fonte("mono", 22),
        fill=cinza,
        anchor="mm",
    )

    mascara = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(mascara)
    md.rounded_rectangle((0, 0, tw - 1, th - 1), 36, fill=255)
    for cx in (0, tw):
        md.ellipse((cx - 34, perf_y - 34, cx + 34, perf_y + 34), fill=0)

    sombra = Image.new("L", (W, H), 0)
    sombra.paste(mascara, (tx, ty + 20))
    sombra = sombra.filter(ImageFilter.GaussianBlur(28)).point(lambda p: int(p * 0.6))
    fundo.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), sombra)
    fundo.paste(ticket, (tx, ty), mascara)
    return fundo


def gerar_vitrine_png(titulo_card, subtitulo, itens, rodape_txt):
    """Gera um card vertical 1080x1920 (status do WhatsApp) com grade 2x2 de 4 filmes."""
    W, H = 1080, 1920
    fundo = Image.new("RGB", (W, H), (13, 17, 23))

    posters_abertos = []
    for _, pbytes in itens:
        img_p = None
        if pbytes:
            try:
                img_p = Image.open(BytesIO(pbytes)).convert("RGB")
            except OSError:
                img_p = None
        posters_abertos.append(img_p)

    primeiro_poster = next((p for p in posters_abertos if p is not None), None)
    if primeiro_poster:
        bg_blur = ImageOps.fit(primeiro_poster, (W, H)).filter(ImageFilter.GaussianBlur(42))
        fundo = Image.blend(bg_blur, Image.new("RGB", (W, H), (10, 14, 20)), 0.72)

    d = ImageDraw.Draw(fundo)
    d.rounded_rectangle((330, 75, 750, 125), 25, fill=(30, 41, 59), outline=(88, 166, 255), width=2)
    _desenhar_texto(d, (W // 2, 100), "TMDB BUSCADOR • STATUS", font=_fonte("negrito", 22), fill=(88, 166, 255), anchor="mm")

    f_tit, txt_tit = _ajustar_linha(d, titulo_card.upper(), "titulo", 920, 62, 38)
    _desenhar_texto(d, (W // 2, 175), txt_tit, font=f_tit, fill="white", anchor="mm")
    f_sub, txt_sub = _ajustar_linha(d, subtitulo, "normal", 920, 28, 20)
    _desenhar_texto(d, (W // 2, 232), txt_sub, font=f_sub, fill=(160, 174, 192), anchor="mm")

    cw, ch = 435, 635
    posicoes = [(85, 290), (560, 290), (85, 965), (560, 965)]
    for idx, (filme, _) in enumerate(itens[:4]):
        cx, cy = posicoes[idx]
        d.rounded_rectangle((cx, cy, cx + cw, cy + ch), 28, fill=(22, 27, 34), outline=(48, 54, 61), width=2)

        pw, ph = cw - 32, 485
        px, py = cx + 16, cy + 16
        img_p = posters_abertos[idx]
        if img_p:
            mascara = Image.new("L", (pw, ph), 0)
            ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 20, fill=255)
            fundo.paste(ImageOps.fit(img_p, (pw, ph)), (px, py), mascara)
        else:
            d.rounded_rectangle((px, py, px + pw, py + ph), 20, fill=(33, 38, 45))
            _desenhar_texto(d, 
                (px + pw // 2, py + ph // 2),
                "SEM PÔSTER",
                font=_fonte("negrito", 28),
                fill=(139, 148, 158),
                anchor="mm",
            )

        d.rounded_rectangle((px + 14, py + 14, px + 82, py + 62), 14, fill=(190, 30, 45))
        _desenhar_texto(d, (px + 48, py + 38), f"#{idx + 1}", font=_fonte("titulo", 26), fill="white", anchor="mm")

        nota_p = filme.get("nota_pessoal")
        nota_val = nota_p if nota_p is not None else filme.get("vote_average", 0)
        cor_nota = (240, 192, 64) if nota_p is not None else (88, 166, 255)
        if nota_val:
            d.rounded_rectangle((px + pw - 130, py + 14, px + pw - 14, py + 62), 14, fill=(13, 17, 23))
            _desenhar_texto(d, 
                (px + pw - 72, py + 38),
                f"★ {nota_val:.1f}".replace(".", ","),
                font=_fonte("negrito", 25),
                fill=cor_nota,
                anchor="mm",
            )

        ano = (filme.get("release_date") or "")[:4]
        nome = filme.get("title", "Sem título")
        titulo_item = f"{nome} ({ano})" if ano else nome
        f_item, linhas_item, lh_item = _ajustar_bloco(
            d, titulo_item, "negrito", cw - 36, 95, 27, 19, max_linhas=2, entrelinha=1.2
        )
        ty = py + ph + 20 + max(0, (90 - len(linhas_item) * lh_item) // 2)
        for linha in linhas_item:
            _desenhar_texto(d, (cx + cw // 2, ty), linha, font=f_item, fill="white", anchor="ma")
            ty += lh_item

    d.rounded_rectangle((85, 1650, W - 85, 1765), 24, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    f_rod, txt_rod = _ajustar_linha(d, rodape_txt, "negrito", W - 230, 30, 20)
    _desenhar_texto(d, (W // 2, 1707), txt_rod, font=f_rod, fill=(240, 192, 64), anchor="mm")
    _desenhar_texto(d, 
        (W // 2, 1835),
        "Gerado no TMDB Buscador de Filmes",
        font=_fonte("mono", 22),
        fill=(139, 148, 158),
        anchor="mm",
    )
    return fundo


def gerar_wrapped_png(favoritos, poster_destaque_bytes=None, series_info=None):
    """Gera um card 1080x1920 estilo Retrospectiva / Wrapped para Status/Stories."""
    W, H = 1080, 1920
    fundo = Image.new("RGB", (W, H), (13, 17, 23))

    poster_top = None
    if poster_destaque_bytes:
        try:
            poster_top = Image.open(BytesIO(poster_destaque_bytes)).convert("RGB")
        except OSError:
            poster_top = None

    if poster_top:
        bg_blur = ImageOps.fit(poster_top, (W, H)).filter(ImageFilter.GaussianBlur(45))
        fundo = Image.blend(bg_blur, Image.new("RGB", (W, H), (10, 14, 22)), 0.74)

    d = ImageDraw.Draw(fundo)

    assistidos = [f for f in favoritos if f.get("assistido", False)]
    nao_assistidos = [f for f in favoritos if not f.get("assistido", False)]
    fonte_metricas = assistidos if assistidos else favoritos

    minutos_totais = sum(f.get("duracao") or 115 for f in assistidos)
    series_info = series_info or {"minutos": 0, "episodios": 0, "total": 0}
    horas, mins = divmod(minutos_totais + series_info["minutos"], 60)
    sub_horas = (
        f"{minutos_totais // 60}h filmes + {series_info['minutos'] // 60}h séries"
        if series_info["minutos"]
        else f"{minutos_totais} min de cinema"
    )
    notas_tmdb = [f.get("vote_average", 0) for f in fonte_metricas if f.get("vote_average")]
    notas_pessoais = [f.get("nota_pessoal") for f in favoritos if f.get("nota_pessoal") is not None]
    media_tmdb = sum(notas_tmdb) / len(notas_tmdb) if notas_tmdb else 0.0
    media_pessoal = sum(notas_pessoais) / len(notas_pessoais) if notas_pessoais else media_tmdb

    genero_count = {}
    decada_count = {}
    for fm in fonte_metricas:
        gens = fm.get("generos") or [
            _GENEROS_POR_ID[gid] for gid in fm.get("genre_ids", []) if gid in _GENEROS_POR_ID
        ]
        for g in gens:
            genero_count[g] = genero_count.get(g, 0) + 1
        ano_s = (fm.get("release_date") or "")[:4]
        if ano_s.isdigit():
            dec = f"Anos {(int(ano_s) // 10) * 10}"
            decada_count[dec] = decada_count.get(dec, 0) + 1

    top_generos = sorted(genero_count.items(), key=lambda x: x[1], reverse=True)[:4]
    top_decada, top_decada_qtd = (
        sorted(decada_count.items(), key=lambda x: x[1], reverse=True)[0]
        if decada_count
        else ("Variadas", len(fonte_metricas))
    )

    ranking = sorted(
        favoritos,
        key=lambda f: (
            f.get("nota_pessoal") is not None,
            f.get("nota_pessoal") or 0,
            f.get("assistido", False),
            f.get("vote_average", 0),
        ),
        reverse=True,
    )
    filme_top1 = ranking[0] if ranking else {}

    # Cabeçalho
    d.rounded_rectangle((270, 62, 810, 112), 25, fill=(30, 27, 54), outline=(168, 85, 247), width=2)
    _desenhar_texto(d, 
        (W // 2, 87),
        "★ TMDB BUSCADOR • RETROSPECTIVA",
        font=_fonte("negrito", 22),
        fill=(192, 132, 252),
        anchor="mm",
    )
    f_tit, txt_tit = _ajustar_linha(d, "MEU CINEMA WRAPPED", "titulo", 920, 58, 38)
    _desenhar_texto(d, (W // 2, 162), txt_tit, font=f_tit, fill="white", anchor="mm")
    _desenhar_texto(d, 
        (W // 2, 216),
        f"Resumo da minha jornada cinematográfica • {datetime.now().year}",
        font=_fonte("normal", 25),
        fill=(160, 174, 192),
        anchor="mm",
    )

    # Bloco Herói: Pôster #1 à esquerda + 4 Cards de Métricas à direita
    px, py, pw, ph = 85, 265, 300, 450
    d.rounded_rectangle((px - 4, py - 4, px + pw + 4, py + ph + 4), 26, fill=(22, 27, 34), outline=(240, 192, 64), width=3)
    if poster_top:
        mascara = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 22, fill=255)
        fundo.paste(ImageOps.fit(poster_top, (pw, ph)), (px, py), mascara)
    else:
        d.rounded_rectangle((px, py, px + pw, py + ph), 22, fill=(33, 38, 45))
        _desenhar_texto(d, (px + pw // 2, py + ph // 2), "FILME Nº 1", font=_fonte("negrito", 28), fill=(139, 148, 158), anchor="mm")

    d.rounded_rectangle((px + 12, py + 12, px + 188, py + 54), 12, fill=(190, 30, 45))
    _desenhar_texto(d, (px + 100, py + 33), "★ FILME Nº 1", font=_fonte("negrito", 20), fill="white", anchor="mm")

    d.rounded_rectangle((px, py + ph - 92, px + pw, py + ph), 22, fill=(13, 17, 23))
    tit_top1 = filme_top1.get("title", "Favorito")
    f_t1, l_t1, lh_t1 = _ajustar_bloco(d, tit_top1, "negrito", pw - 24, 72, 23, 17, max_linhas=2, entrelinha=1.15)
    ty1 = py + ph - 82 + max(0, (70 - len(l_t1) * lh_t1) // 2)
    for ln in l_t1:
        _desenhar_texto(d, (px + pw // 2, ty1), ln, font=f_t1, fill=(240, 192, 64), anchor="ma")
        ty1 += lh_t1

    metricas = [
        ("FILMES VISTOS", str(len(assistidos)), f"de {len(favoritos)} na lista", (74, 222, 128)),
        ("HORAS DE TELA", f"{horas}h {mins:02d}m", sub_horas, (192, 132, 252)),
        (
            "★ SUA MÉDIA" if notas_pessoais else "★ MÉDIA TMDB",
            f"{media_pessoal:.1f}".replace(".", ","),
            f"TMDB: {media_tmdb:.1f} • {len(nao_assistidos)} na fila".replace(".", ","),
            (240, 192, 64),
        ),
        ("DÉCADA Nº 1", top_decada, f"{top_decada_qtd} filme(s) da época", (56, 189, 248)),
    ]
    mw, mh = 278, 214
    pos_m = [(415, 265), (717, 265), (415, 501), (717, 501)]
    for idx, (rotulo, valor_p, sub_p, cor_m) in enumerate(metricas):
        mx, my = pos_m[idx]
        d.rounded_rectangle((mx, my, mx + mw, my + mh), 22, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
        _desenhar_texto(d, (mx + 22, my + 34), rotulo, font=_fonte("negrito", 20), fill=(160, 174, 192))
        f_vm, txt_vm = _ajustar_linha(d, valor_p, "titulo", mw - 44, 48, 28)
        _desenhar_texto(d, (mx + 22, my + 108), txt_vm, font=f_vm, fill=cor_m, anchor="lm")
        f_sm, txt_sm = _ajustar_linha(d, sub_p, "normal", mw - 44, 21, 16)
        _desenhar_texto(d, (mx + 22, my + 172), txt_sm, font=f_sm, fill=(139, 148, 158))

    # Seção Top Gêneros
    d.rounded_rectangle((85, 750, W - 85, 1185), 26, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    _desenhar_texto(d, (125, 798), "MEU DNA DE CINEMA (TOP GÊNEROS)", font=_fonte("negrito", 26), fill="white")

    if top_generos:
        total_g = sum(c for _, c in top_generos) or 1
        cores_g = [(88, 166, 255), (168, 85, 247), (240, 192, 64), (34, 197, 94)]
        for idx, (nome_g, qtd_g) in enumerate(top_generos):
            gy = 852 + idx * 78
            pct = int(round((qtd_g / total_g) * 100))
            cor_barra = cores_g[idx % len(cores_g)]
            _desenhar_texto(d, (125, gy), f"#{idx + 1}  {nome_g}", font=_fonte("negrito", 24), fill="white")
            _desenhar_texto(d, (W - 125, gy), f"{qtd_g} filme(s) • {pct}%", font=_fonte("negrito", 22), fill=(160, 174, 192), anchor="ra")
            bx1, by1, bx2, by2 = 125, gy + 34, W - 125, gy + 54
            d.rounded_rectangle((bx1, by1, bx2, by2), 10, fill=(13, 17, 23))
            larg_fill = max(24, int((bx2 - bx1) * (qtd_g / total_g)))
            d.rounded_rectangle((bx1, by1, bx1 + larg_fill, by2), 10, fill=cor_barra)
    else:
        _desenhar_texto(d, 
            (W // 2, 975),
            "Adicione e marque filmes como assistidos para revelar seus gêneros favoritos!",
            font=_fonte("normal", 24),
            fill=(139, 148, 158),
            anchor="mm",
        )

    # Seção Pódio Top 3 Filmes
    d.rounded_rectangle((85, 1215, W - 85, 1615), 26, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    _desenhar_texto(d, (125, 1262), "★ PÓDIO DOS MEUS FAVORITOS", font=_fonte("negrito", 26), fill="white")

    medalhas = ["#1", "#2", "#3"]
    for idx, fm in enumerate(ranking[:3]):
        py_item = 1315 + idx * 92
        d.rounded_rectangle((120, py_item, W - 120, py_item + 76), 16, fill=(13, 17, 23), outline=(48, 54, 61), width=1)
        _desenhar_texto(d, (145, py_item + 38), medalhas[idx], font=_fonte("negrito", 25), fill=(240, 192, 64), anchor="lm")
        ano_f = (fm.get("release_date") or "")[:4]
        tit_f = f"{fm.get('title', 'Sem título')} ({ano_f})" if ano_f else fm.get("title", "Sem título")
        f_tf, txt_tf = _ajustar_linha(d, tit_f, "negrito", 560, 25, 18)
        _desenhar_texto(d, (225, py_item + 38), txt_tf, font=f_tf, fill="white", anchor="lm")

        nota_p = fm.get("nota_pessoal")
        nota_v = nota_p if nota_p is not None else fm.get("vote_average", 0)
        txt_n = f"★ {nota_v:.1f}".replace(".", ",")
        _desenhar_texto(d, (W - 145, py_item + 38), txt_n, font=_fonte("negrito", 24), fill=(240, 192, 64), anchor="rm")

    # Banner Personalidade Cinéfila
    gen_principal = top_generos[0][0].upper() if top_generos else "CINEMA"
    if len(assistidos) >= 25:
        nivel = f"LENDA DE {gen_principal}"
    elif len(assistidos) >= 10:
        nivel = f"MARATONISTA DE {gen_principal}"
    elif len(assistidos) >= 4:
        nivel = f"EXPLORADOR DE {gen_principal}"
    else:
        nivel = f"FÃ DE {gen_principal}"

    d.rounded_rectangle((85, 1645, W - 85, 1775), 24, fill=(30, 27, 54), outline=(168, 85, 247), width=2)
    _desenhar_texto(d, (W // 2, 1682), "PERSONALIDADE CINÉFILA", font=_fonte("negrito", 20), fill=(192, 132, 252), anchor="mm")
    f_per, txt_per = _ajustar_linha(d, nivel, "titulo", W - 220, 36, 22)
    _desenhar_texto(d, (W // 2, 1732), txt_per, font=f_per, fill=(240, 192, 64), anchor="mm")

    rodape = (
        f"+ {series_info['episodios']} EPISÓDIOS DE {series_info['total']} SÉRIES  •  TMDB BUSCADOR"
        if series_info["episodios"]
        else "Gerado no TMDB Buscador de Filmes"
    )
    f_rod, txt_rod = _ajustar_linha(d, rodape, "mono", W - 160, 22, 16)
    _desenhar_texto(d, (W // 2, 1840), txt_rod, font=f_rod, fill=(139, 148, 158), anchor="mm")
    return fundo


def gerar_cinema_ano_png(r: dict, poster_bytes=None):
    """Card 1080x1920 com o resumo das idas ao cinema do ano (resumo_cinema)."""
    W, H = 1080, 1920
    fundo = Image.new("RGB", (W, H), (13, 17, 23))
    poster = None
    if poster_bytes:
        try:
            poster = Image.open(BytesIO(poster_bytes)).convert("RGB")
        except OSError:
            poster = None
    if poster:
        bg_blur = ImageOps.fit(poster, (W, H)).filter(ImageFilter.GaussianBlur(45))
        fundo = Image.blend(bg_blur, Image.new("RGB", (W, H), (10, 14, 22)), 0.76)
    d = ImageDraw.Draw(fundo)
    dourado, cinza, cinza_claro = (240, 192, 64), (139, 148, 158), (160, 174, 192)
    vermelho = (225, 29, 72)

    # Cabeçalho
    d.rounded_rectangle((300, 62, 780, 112), 25, fill=(45, 18, 28), outline=vermelho, width=2)
    _desenhar_texto(d, (W // 2, 87), "★ TMDB BUSCADOR • CINEMA", font=_fonte("negrito", 22), fill=(251, 113, 133), anchor="mm")
    f_tit, txt_tit = _ajustar_linha(d, f"MEU {r['ano']} NO CINEMA", "titulo", 920, 58, 38)
    _desenhar_texto(d, (W // 2, 162), txt_tit, font=f_tit, fill="white", anchor="mm")
    sub = f"{r['total']} ida(s) à sala escura, {r['filmes']} filme(s) diferente(s)"
    f_sub, sub = _ajustar_linha(d, sub, "normal", 920, 25, 18)
    _desenhar_texto(d, (W // 2, 216), sub, font=f_sub, fill=cinza_claro, anchor="mm")

    # Pôster do destaque + 4 métricas
    filme_dest, rotulo_dest = destaque_cinema(r)
    px, py, pw, ph = 85, 265, 300, 450
    d.rounded_rectangle((px - 4, py - 4, px + pw + 4, py + ph + 4), 26, fill=(22, 27, 34), outline=dourado, width=3)
    if poster:
        mascara = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 22, fill=255)
        fundo.paste(ImageOps.fit(poster, (pw, ph)), (px, py), mascara)
    else:
        d.rounded_rectangle((px, py, px + pw, py + ph), 22, fill=(33, 38, 45))
        _desenhar_texto(d, (px + pw // 2, py + ph // 2), "SEM PÔSTER", font=_fonte("negrito", 28), fill=cinza, anchor="mm")
    if filme_dest:
        f_rot, txt_rot = _ajustar_linha(d, rotulo_dest, "negrito", pw - 30, 19, 14)
        larg_rot = int(d.textlength(txt_rot, font=f_rot)) + 28
        d.rounded_rectangle((px + 12, py + 12, px + 12 + larg_rot, py + 52), 12, fill=vermelho)
        _desenhar_texto(d, (px + 26, py + 32), txt_rot, font=f_rot, fill="white", anchor="lm")
        d.rounded_rectangle((px, py + ph - 92, px + pw, py + ph), 22, fill=(13, 17, 23))
        f_t, l_t, lh_t = _ajustar_bloco(d, filme_dest.get("title", ""), "negrito", pw - 24, 72, 23, 17, max_linhas=2, entrelinha=1.15)
        ty = py + ph - 82 + max(0, (70 - len(l_t) * lh_t) // 2)
        for ln in l_t:
            _desenhar_texto(d, (px + pw // 2, ty), ln, font=f_t, fill=dourado, anchor="ma")
            ty += lh_t

    horas, mins = divmod(r["minutos"], 60)
    reprises_total = sum(v - 1 for _, v in r["reprises"])
    if r["qtd_precos"]:
        quarta = ("GASTO EM INGRESSOS", formatar_reais(r["gasto"]), f"média {formatar_reais(r['gasto'] / r['qtd_precos'])}", (56, 189, 248))
    else:
        quarta = ("LANÇAMENTOS", str(r["lancamentos"]), f"idas a filmes de {r['ano']}", (56, 189, 248))
    metricas = [
        ("IDAS AO CINEMA", str(r["total"]), f"{r['filmes']} filme(s) diferente(s)", (74, 222, 128)),
        ("HORAS NA SALA", f"{horas}h {mins:02d}m", f"{r['minutos'] / 1440:.1f} dia(s) de tela".replace(".", ","), (192, 132, 252)),
        ("REPRISES", str(reprises_total), f"{len(r['reprises'])} filme(s) vistos 2x+", dourado),
        quarta,
    ]
    mw, mh = 278, 214
    for (mx, my), (rotulo, valor, sub_m, cor) in zip([(415, 265), (717, 265), (415, 501), (717, 501)], metricas):
        d.rounded_rectangle((mx, my, mx + mw, my + mh), 22, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
        f_r, txt_r = _ajustar_linha(d, rotulo, "negrito", mw - 44, 20, 15)
        _desenhar_texto(d, (mx + 22, my + 34), txt_r, font=f_r, fill=cinza_claro)
        f_v, txt_v = _ajustar_linha(d, valor, "titulo", mw - 44, 48, 26)
        _desenhar_texto(d, (mx + 22, my + 108), txt_v, font=f_v, fill=cor, anchor="lm")
        f_s, txt_s = _ajustar_linha(d, sub_m, "normal", mw - 44, 21, 15)
        _desenhar_texto(d, (mx + 22, my + 172), txt_s, font=f_s, fill=cinza)

    # Gêneros (cada ida conta: filme visto 2x soma 2x)
    d.rounded_rectangle((85, 750, W - 85, 1130), 26, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    _desenhar_texto(d, (125, 798), "O QUE EU FUI VER (GÊNEROS)", font=_fonte("negrito", 26), fill="white")
    top_g = r["generos"][:4]
    if top_g:
        cores_g = [(225, 29, 72), (168, 85, 247), (240, 192, 64), (56, 189, 248)]
        maior = top_g[0][1]
        for idx, (nome_g, qtd_g) in enumerate(top_g):
            gy = 850 + idx * 68
            _desenhar_texto(d, (125, gy), f"#{idx + 1}  {nome_g}", font=_fonte("negrito", 24), fill="white")
            _desenhar_texto(d, (W - 125, gy), f"{qtd_g}x", font=_fonte("negrito", 22), fill=cinza_claro, anchor="ra")
            bx1, by1, bx2, by2 = 125, gy + 34, W - 125, gy + 52
            d.rounded_rectangle((bx1, by1, bx2, by2), 9, fill=(13, 17, 23))
            d.rounded_rectangle((bx1, by1, bx1 + max(24, int((bx2 - bx1) * qtd_g / maior)), by2), 9, fill=cores_g[idx])
    else:
        _desenhar_texto(d, (W // 2, 950), "Sem gêneros registrados ainda", font=_fonte("normal", 24), fill=cinza, anchor="mm")

    # Mês a mês
    d.rounded_rectangle((85, 1160, W - 85, 1590), 26, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
    _desenhar_texto(d, (125, 1208), "MÊS A MÊS", font=_fonte("negrito", 26), fill="white")
    if r["sem_mes"]:
        _desenhar_texto(d, (W - 125, 1208), f"+ {r['sem_mes']} sem data", font=_fonte("negrito", 22), fill=cinza, anchor="ra")
    maior_mes = max(r["meses"]) or 1
    base_y, alt_max, col_w = 1515, 230, (W - 250) / 12
    for i, qtd in enumerate(r["meses"]):
        cx = 125 + col_w * i + col_w / 2
        if qtd:
            topo = base_y - max(14, int(alt_max * qtd / maior_mes))
            d.rounded_rectangle((cx - 22, topo, cx + 22, base_y), 10, fill=vermelho if qtd == maior_mes else (88, 166, 255))
            _desenhar_texto(d, (cx, topo - 12), str(qtd), font=_fonte("negrito", 22), fill="white", anchor="ms")
        else:
            d.rounded_rectangle((cx - 22, base_y - 6, cx + 22, base_y), 3, fill=(48, 54, 61))
        _desenhar_texto(d, (cx, base_y + 36), MESES_NOMES[i][:3].upper(), font=_fonte("negrito", 19), fill=cinza_claro, anchor="ms")

    # Faixa de destaque
    if r["cinemas"]:
        nome_c, qtd_c = r["cinemas"][0]
        rot_f, txt_f = "MEU CINEMA DO ANO", f"{nome_c.upper()} • {qtd_c}X"
    elif any(r["dias_semana"]):
        dia_fav = max(range(7), key=lambda i: r["dias_semana"][i])
        rot_f, txt_f = "DIA FAVORITO PARA CINEMA", DIAS_SEMANA_NOMES[dia_fav].upper()
    elif r["generos"]:
        rot_f, txt_f = "MEU GÊNERO DO ANO", f"{r['generos'][0][0].upper()} • {r['generos'][0][1]}X"
    else:
        rot_f, txt_f = "BORA PRO CINEMA", "A PRIMEIRA SESSÃO DO ANO TE ESPERA"
    d.rounded_rectangle((85, 1620, W - 85, 1775), 24, fill=(45, 18, 28), outline=vermelho, width=2)
    _desenhar_texto(d, (W // 2, 1665), rot_f, font=_fonte("negrito", 20), fill=(251, 113, 133), anchor="mm")
    f_f, txt_f = _ajustar_linha(d, txt_f, "titulo", W - 220, 36, 22)
    _desenhar_texto(d, (W // 2, 1722), txt_f, font=f_f, fill=dourado, anchor="mm")

    _desenhar_texto(d, (W // 2, 1840), "Gerado no TMDB Buscador de Filmes", font=_fonte("mono", 22), fill=cinza, anchor="mm")
    return fundo


def gerar_batalha_png(f1: dict, bytes1: bytes | None, f2: dict, bytes2: bytes | None, vencedor_idx: int = 0):
    """Gera um card vertical 1080x1920 comparando 2 filmes lado a lado para enquete no Status / Stories."""
    W, H = 1080, 1920
    fundo = Image.new("RGB", (W, H), (13, 17, 23))
    posters = []
    for b in (bytes1, bytes2):
        if b:
            try:
                posters.append(Image.open(BytesIO(b)).convert("RGB"))
            except Exception:
                posters.append(None)
        else:
            posters.append(None)

    base_bg = posters[0] or posters[1]
    if base_bg:
        bg_img = ImageOps.fit(base_bg, (W, H)).filter(ImageFilter.GaussianBlur(48))
        fundo = Image.blend(bg_img, fundo, 0.78)

    d = ImageDraw.Draw(fundo)
    d.rounded_rectangle((45, 70, W - 45, H - 70), 38, outline=(88, 166, 255), width=2)

    # Cabeçalho
    d.rounded_rectangle((280, 105, W - 280, 155), 18, fill=(225, 29, 72))
    _desenhar_texto(d, (W // 2, 130), "BATALHA DE FILMES • 1 VS 1", font=_fonte("negrito", 22), fill="white", anchor="mm")
    _desenhar_texto(d, (W // 2, 200), "QUAL VOCÊ PREFERE?", font=_fonte("titulo", 46), fill="white", anchor="mm")

    # Pôsteres lado a lado
    pw, ph = 400, 600
    pos_x = [85, W - 85 - pw]
    py = 260
    for idx, (fm, p_img) in enumerate([(f1, posters[0]), (f2, posters[1])]):
        px = pos_x[idx]
        eh_venc = (vencedor_idx == idx + 1)
        cor_borda = (74, 222, 128) if eh_venc else (240, 192, 64)
        d.rounded_rectangle((px - 4, py - 4, px + pw + 4, py + ph + 4), 24, fill=(22, 27, 34), outline=cor_borda, width=4 if eh_venc else 2)
        if p_img:
            mascara = Image.new("L", (pw, ph), 0)
            ImageDraw.Draw(mascara).rounded_rectangle((0, 0, pw - 1, ph - 1), 20, fill=255)
            fundo.paste(ImageOps.fit(p_img, (pw, ph)), (px, py), mascara)
        else:
            d.rounded_rectangle((px, py, px + pw, py + ph), 20, fill=(33, 38, 45))
            _desenhar_texto(d, (px + pw // 2, py + ph // 2), "SEM PÔSTER", font=_fonte("negrito", 28), fill=(139, 148, 158), anchor="mm")

        if eh_venc:
            d.rounded_rectangle((px + 20, py + 16, px + 240, py + 60), 14, fill=(22, 163, 74))
            _desenhar_texto(d, (px + 130, py + 38), "★ MEU ESCOLHIDO", font=_fonte("negrito", 20), fill="white", anchor="mm")

        d.rounded_rectangle((px, py + ph - 105, px + pw, py + ph), 20, fill=(13, 17, 23))
        tit = fm.get("title", "Sem título")
        f_t, l_t, lh_t = _ajustar_bloco(d, tit, "negrito", pw - 28, 84, 26, 18, max_linhas=2, entrelinha=1.15)
        ty = py + ph - 92 + max(0, (80 - len(l_t) * lh_t) // 2)
        for ln in l_t:
            _desenhar_texto(d, (px + pw // 2, ty), ln, font=f_t, fill="white", anchor="ma")
            ty += lh_t

    # Selo VS central
    d.ellipse((W // 2 - 52, py + ph // 2 - 52, W // 2 + 52, py + ph // 2 + 52), fill=(225, 29, 72), outline="white", width=4)
    _desenhar_texto(d, (W // 2, py + ph // 2), "VS", font=_fonte("titulo", 40), fill="white", anchor="mm")

    # Tabela comparativa
    def _extrair_gen(fm):
        gs = fm.get("generos") or [_GENEROS_POR_ID[gid] for gid in fm.get("genre_ids", []) if gid in _GENEROS_POR_ID]
        return gs[0] if gs else "Cinema"

    n_tmdb1, n_tmdb2 = float(f1.get("vote_average") or 0), float(f2.get("vote_average") or 0)
    np1, np2 = f1.get("nota_pessoal"), f2.get("nota_pessoal")
    dur1, dur2 = int(f1.get("duracao") or 115), int(f2.get("duracao") or 115)
    ano1 = (f1.get("release_date") or "—")[:4] or "—"
    ano2 = (f2.get("release_date") or "—")[:4] or "—"

    linhas_comp = [
        (
            "NOTA TMDB",
            f"★ {n_tmdb1:.1f}".replace(".", ","),
            f"★ {n_tmdb2:.1f}".replace(".", ","),
            1 if n_tmdb1 > n_tmdb2 else (2 if n_tmdb2 > n_tmdb1 else 0),
        ),
        (
            "MINHA NOTA",
            f"★ {np1:.1f}".replace(".", ",") if np1 is not None else "—",
            f"★ {np2:.1f}".replace(".", ",") if np2 is not None else "—",
            1 if (np1 or -1) > (np2 or -1) else (2 if (np2 or -1) > (np1 or -1) else 0),
        ),
        (
            "DURAÇÃO",
            formatar_duracao(dur1),
            formatar_duracao(dur2),
            0,
        ),
        (
            "ANO DE ESTREIA",
            ano1,
            ano2,
            0,
        ),
        (
            "GÊNERO PRINCIPAL",
            _extrair_gen(f1),
            _extrair_gen(f2),
            0,
        ),
    ]

    cy_base = 915
    for idx, (rotulo, v1, v2, melhor) in enumerate(linhas_comp):
        ry = cy_base + idx * 140
        d.rounded_rectangle((85, ry, W - 85, ry + 116), 22, fill=(22, 27, 34), outline=(48, 54, 61), width=2)
        _desenhar_texto(d, (W // 2, ry + 32), rotulo, font=_fonte("negrito", 20), fill=(160, 174, 192), anchor="mm")

        cor1 = (74, 222, 128) if melhor == 1 else (240, 192, 64)
        cor2 = (74, 222, 128) if melhor == 2 else (240, 192, 64)
        f_v1, t_v1 = _ajustar_linha(d, str(v1), "titulo", 340, 34, 22)
        f_v2, t_v2 = _ajustar_linha(d, str(v2), "titulo", 340, 34, 22)
        _desenhar_texto(d, (285, ry + 78), t_v1, font=f_v1, fill=cor1, anchor="mm")
        _desenhar_texto(d, (W - 285, ry + 78), t_v2, font=f_v2, fill=cor2, anchor="mm")
        d.line((W // 2, ry + 56, W // 2, ry + 100), fill=(48, 54, 61), width=2)

    # Rodapé de Enquete
    d.rounded_rectangle((85, 1645, W - 85, 1775), 24, fill=(30, 27, 54), outline=(88, 166, 255), width=2)
    if vencedor_idx in (1, 2):
        escolhido_nome = (f1 if vencedor_idx == 1 else f2).get("title", "")
        _desenhar_texto(d, (W // 2, 1682), "MEU VENCEDOR DESTA BATALHA", font=_fonte("negrito", 20), fill=(74, 222, 128), anchor="mm")
        f_vn, t_vn = _ajustar_linha(d, escolhido_nome.upper(), "titulo", W - 220, 34, 20)
        _desenhar_texto(d, (W // 2, 1732), t_vn, font=f_vn, fill=(240, 192, 64), anchor="mm")
    else:
        _desenhar_texto(d, (W // 2, 1685), "DUELO DE GIGANTES", font=_fonte("negrito", 20), fill=(88, 166, 255), anchor="mm")
        _desenhar_texto(d, (W // 2, 1732), "RESPONDA QUAL É O SEU FAVORITO!", font=_fonte("titulo", 30), fill=(240, 192, 64), anchor="mm")

    _desenhar_texto(d, (W // 2, 1840), "Gerado no TMDB Buscador de Filmes", font=_fonte("mono", 22), fill=(139, 148, 158), anchor="mm")
    return fundo


_PAISES_INFO = {
    "US": ("🇺🇸", "Estados Unidos", "Américas"),
    "BR": ("🇧🇷", "Brasil", "Américas"),
    "GB": ("🇬🇧", "Reino Unido", "Europa"),
    "FR": ("🇫🇷", "França", "Europa"),
    "JP": ("🇯🇵", "Japão", "Ásia"),
    "KR": ("🇰🇷", "Coreia do Sul", "Ásia"),
    "DE": ("🇩🇪", "Alemanha", "Europa"),
    "IT": ("🇮🇹", "Itália", "Europa"),
    "ES": ("🇪🇸", "Espanha", "Europa"),
    "CA": ("🇨🇦", "Canadá", "Américas"),
    "AU": ("🇦🇺", "Austrália", "Oceania"),
    "MX": ("🇲🇽", "México", "Américas"),
    "AR": ("🇦🇷", "Argentina", "Américas"),
    "CN": ("🇨🇳", "China", "Ásia"),
    "HK": ("🇭🇰", "Hong Kong", "Ásia"),
    "IN": ("🇮🇳", "Índia", "Ásia"),
    "NZ": ("🇳🇿", "Nova Zelândia", "Oceania"),
    "SE": ("🇸🇪", "Suécia", "Europa"),
    "DK": ("🇩🇰", "Dinamarca", "Europa"),
    "NO": ("🇳🇴", "Noruega", "Europa"),
    "IE": ("🇮🇪", "Irlanda", "Europa"),
    "BE": ("🇧🇪", "Bélgica", "Europa"),
    "NL": ("🇳🇱", "Holanda", "Europa"),
    "RU": ("🇷🇺", "Rússia", "Europa"),
    "PL": ("🇵🇱", "Polônia", "Europa"),
    "PT": ("🇵🇹", "Portugal", "Europa"),
    "CH": ("🇨🇭", "Suíça", "Europa"),
    "AT": ("🇦🇹", "Áustria", "Europa"),
    "TW": ("🇹🇼", "Taiwan", "Ásia"),
    "TH": ("🇹🇭", "Tailândia", "Ásia"),
    "ZA": ("🇿🇦", "África do Sul", "África"),
    "CO": ("🇨🇴", "Colômbia", "Américas"),
    "CL": ("🇨🇱", "Chile", "Américas"),
}


def _obter_info_pais(codigo_iso: str) -> tuple[str, str, str]:
    iso = (codigo_iso or "").strip().upper()
    if iso in _PAISES_INFO:
        return _PAISES_INFO[iso]
    if len(iso) == 2 and iso.isalpha():
        bandeira = chr(0x1F1E6 + ord(iso[0]) - ord("A")) + chr(0x1F1E6 + ord(iso[1]) - ord("A"))
        return (bandeira, iso, "Outros")
    return ("🌍", iso or "Desconhecido", "Outros")


def gerar_tierlist_png(tiers_itens: list, titulo_topo: str = "MINHA TIER LIST DE FILMES"):
    """Gera um card vertical 1080x1920 (S / A / B / C / D) estilo TierMaker para Stories / Status."""
    W, H = 1080, 1920
    bg_color = (13, 17, 23)
    card_bg = (22, 27, 34)
    gold = (240, 192, 64)
    accent = (88, 166, 255)
    white = (255, 255, 255)
    gray = (139, 148, 158)
    border_c = (48, 54, 61)

    img = Image.new("RGB", (W, H), bg_color)
    draw = ImageDraw.Draw(img)

    f_badge = _fonte("negrito", 24)
    f_header = _fonte("titulo", 50)
    f_sub = _fonte("normal", 26)
    f_tier_letra = _fonte("titulo", 82)
    f_tier_nome = _fonte("negrito", 19)
    f_mmeta = _fonte("negrito", 19)
    f_vazio = _fonte("normal", 24)
    f_footer = _fonte("mono", 22)

    cx = W // 2
    draw.rounded_rectangle((cx - 250, 52, cx + 250, 104), radius=26, fill=(28, 35, 45), outline=gold, width=2)
    _desenhar_texto(draw, (cx, 78), "★ RANKING OFICIAL ★", font=f_badge, fill=gold, anchor="mm")
    _desenhar_texto(draw, (cx, 154), titulo_topo.upper(), font=f_header, fill=white, anchor="mm")
    _desenhar_texto(draw, (cx, 206), "Classificação dos filmes da minha coleção por nível", font=f_sub, fill=gray, anchor="mm")

    y_row = 252
    row_h = 286
    gap_y = 18
    left_x = 46
    right_x = W - 46
    badge_w = 175

    total_filmes = 0
    for letra, rotulo, cor_rgb, lista_filmes in tiers_itens:
        total_filmes += len(lista_filmes)
        # Moldura da fileira
        draw.rounded_rectangle(
            (left_x, y_row, right_x, y_row + row_h),
            radius=20,
            fill=card_bg,
            outline=border_c,
            width=2,
        )
        # Bloco colorido da letra do Tier à esquerda
        draw.rounded_rectangle(
            (left_x, y_row, left_x + badge_w, y_row + row_h),
            radius=20,
            fill=cor_rgb,
        )
        draw.rectangle(
            (left_x + badge_w - 20, y_row, left_x + badge_w, y_row + row_h),
            fill=cor_rgb,
        )
        bx = left_x + badge_w // 2
        _desenhar_texto(draw, (bx, y_row + row_h // 2 - 18), letra, font=f_tier_letra, fill=(15, 18, 24), anchor="mm")
        _desenhar_texto(draw, (bx, y_row + row_h - 38), rotulo.upper(), font=f_tier_nome, fill=(15, 18, 24), anchor="mm")

        if not lista_filmes:
            _desenhar_texto(draw, 
                (left_x + badge_w + (right_x - left_x - badge_w) // 2, y_row + row_h // 2),
                "— Nenhum filme neste nível —",
                font=f_vazio,
                fill=gray,
                anchor="mm",
            )
        else:
            pw, ph = 152, 218
            start_x = left_x + badge_w + 24
            esp_x = 24
            for idx, (fm, pbytes) in enumerate(lista_filmes[:4]):
                px = start_x + idx * (pw + esp_x)
                py = y_row + 14
                if pbytes:
                    try:
                        p_img = Image.open(BytesIO(pbytes)).convert("RGB")
                        p_img = ImageOps.fit(p_img, (pw, ph), method=Image.Resampling.LANCZOS)
                    except Exception:
                        p_img = Image.new("RGB", (pw, ph), (33, 38, 45))
                else:
                    p_img = Image.new("RGB", (pw, ph), (33, 38, 45))

                mask_p = Image.new("L", (pw, ph), 0)
                ImageDraw.Draw(mask_p).rounded_rectangle((0, 0, pw, ph), radius=12, fill=255)
                img.paste(p_img, (px, py), mask_p)
                draw.rounded_rectangle((px, py, px + pw, py + ph), radius=12, outline=cor_rgb, width=2)

                nota = fm.get("nota_pessoal")
                if nota is None:
                    nota = fm.get("vote_average", 0)
                nota_str = f"★ {nota:.1f}".replace(".", ",")
                draw.rounded_rectangle(
                    (px + 8, py + ph - 34, px + 92, py + ph - 6),
                    radius=8,
                    fill=(13, 17, 23),
                    outline=gold,
                    width=1,
                )
                _desenhar_texto(draw, (px + 50, py + ph - 20), nota_str, font=f_mmeta, fill=gold, anchor="mm")

                f_t, t_curto = _ajustar_linha(draw, fm.get("title", "Filme"), "negrito", pw, 20, 16)
                _desenhar_texto(draw, (px + pw // 2, py + ph + 24), t_curto, font=f_t, fill=white, anchor="mm")

        y_row += row_h + gap_y

    draw.rounded_rectangle((70, 1775, W - 70, 1845), radius=18, fill=(22, 27, 34), outline=border_c, width=2)
    _desenhar_texto(draw, 
        (cx, 1810),
        f"★ {total_filmes} FILMES CLASSIFICADOS NA TIER LIST   •   TMDB APP",
        font=f_footer,
        fill=accent,
        anchor="mm",
    )
    _desenhar_texto(draw, (cx, 1882), "GERADO NO MEU APP TMDB", font=f_footer, fill=gray, anchor="mm")
    return img



def copiar_imagem_clipboard_windows(img):
    """Copia uma imagem PIL direto para a área de transferência do Windows (CF_DIB)."""
    import ctypes

    buf = BytesIO()
    img.convert("RGB").save(buf, "BMP")
    dados_dib = buf.getvalue()[14:]

    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalFree.argtypes = [ctypes.c_void_p]
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p

    hmem = k32.GlobalAlloc(0x0042, len(dados_dib))
    if not hmem:
        raise OSError("Falha ao alocar memória para a área de transferência.")
    ptr = k32.GlobalLock(hmem)
    if not ptr:
        k32.GlobalFree(hmem)
        raise OSError("Falha ao bloquear memória da área de transferência.")
    ctypes.memmove(ptr, dados_dib, len(dados_dib))
    k32.GlobalUnlock(hmem)

    if not u32.OpenClipboard(None):
        k32.GlobalFree(hmem)
        raise OSError("Não foi possível acessar a área de transferência.")
    try:
        u32.EmptyClipboard()
        if not u32.SetClipboardData(8, hmem):
            k32.GlobalFree(hmem)
            raise OSError("Falha ao copiar imagem para a área de transferência.")
    finally:
        u32.CloseClipboard()


# --- Interface Flet ---

def _arquivo_imagem(caminho, base) -> Path:
    return CACHE_DIR / "img" / f"{_chave_cache(base, caminho)}.jpg"


def baixar_imagem(caminho, base=POSTER_BASE):
    """Imagem do TMDB em bytes (guardada no aparelho: pôsteres não mudam), ou None se não houver ou der erro."""
    if not caminho:
        return None
    arq = _arquivo_imagem(caminho, base)
    try:
        return arq.read_bytes()
    except OSError:
        pass
    try:
        resp = requests.get(f"{base}{caminho}", timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException:
        return None
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_bytes(resp.content)
    except OSError:
        pass
    return resp.content


def src_imagem(caminho, base=POSTER_THUMB):
    """Fonte para ft.Image: os bytes salvos (funciona offline) ou a URL, se ainda não foi baixada."""
    try:
        return _arquivo_imagem(caminho, base).read_bytes()
    except OSError:
        return f"{base}{caminho}"


def imagem_png(img) -> bytes:
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _card(**kwargs):
    """Container de cartão padrão (fundo, borda e cantos do app); qualquer argumento pode ser sobrescrito."""
    kwargs.setdefault("bgcolor", COR_CARD)
    kwargs.setdefault("border", ft.Border.all(1, COR_BORDA))
    kwargs.setdefault("border_radius", 10)
    return ft.Container(**kwargs)


class TMDBFletApp:
    def __init__(self, page: ft.Page):
        self.page = page
        self.page.title = "TMDB - Buscador de Filmes"
        self.page.bgcolor = COR_BG
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.dark_theme = ft.Theme(
            color_scheme_seed=COR_DESTAQUE,
            dialog_theme=ft.DialogTheme(bgcolor=COR_CARD, shape=ft.RoundedRectangleBorder(radius=16)),
            bottom_sheet_theme=ft.BottomSheetTheme(bgcolor=COR_CARD, show_drag_handle=True),
            snackbar_theme=ft.SnackBarTheme(
                behavior=ft.SnackBarBehavior.FLOATING,
                shape=ft.RoundedRectangleBorder(radius=12),
                inset_padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            ),
        )
        self.page.padding = 0

        # Serviços nativos do Flet 1.0 (Android / Desktop)
        self.clipboard = ft.Clipboard()
        self.share = ft.Share()
        self.url_launcher = ft.UrlLauncher()
        self.file_picker = ft.FilePicker()

        # Estado da aplicação
        self.resultados = []
        self.current_view = "lista"
        self.view_anterior = "lista"
        self.filme_atual = None
        self.trailer_url = None
        self.streaming_url = None
        self.streaming_txt = ""
        self.colecao_atual = None
        self.detalhes_atual = None
        self.diretor_atual = None
        self.poster_bytes_atual = None
        self.filtro_fav_status = "todos"
        self.streaming_filtro_id = ""
        self.btns_streaming = {}
        self._contexto_raiox = None
        self._filtro_raiox = "todos"
        self._busca_paginacao = None
        self._debounce_timer = None
        self._search_token = 0
        self._detail_token = 0
        self._generos_map = {}
        self._series_token = 0
        self._aba_series = "minhas"
        self._series_lista_atual = ([], "Séries")
        self._serie_atual = None
        self._serie_detalhes = None
        self._temporadas_cache = {}
        self._temporadas_ui = {}
        self._ultimo_voltar = 0.0
        self._pessoa_atual = None
        self._pessoa_origem = ("lista", None)
        self._ultimo_aviso_offline = 0.0
        self._ordenacao_map = {
            "Data de adição": "data_adicao",
            "Alfabético": "alfabetico",
            "Nota TMDB": "nota_tmdb",
            "Sua Nota": "nota_pessoal",
            "Data de lançamento": "data_lancamento",
        }

        _carregar_api_key_inicial()
        importados = importar_dados_iniciais()
        self._construir_ui()
        ESTADO.ao_offline = self._avisar_offline
        if importados:
            self._notificar(
                f"📥 Dados do PC importados: {importados[0]} filme(s) e {importados[1]} ida(s) ao cinema novos.",
                COR_BOTAO,
            )

        # Voltar do Android: a tela raiz não fecha sozinha, o app decide (ver _on_voltar_sistema)
        raiz = self.page.views[0]
        raiz.can_pop = False
        raiz.on_confirm_pop = self._on_voltar_sistema
        self.page.run_thread(self._carregar_generos_bg)

        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=True)
        else:
            self.page.run_thread(self._executar_trending_bg, self._next_search_token())
        self.page.run_thread(self._rotina_inicial_bg)

    def _next_search_token(self) -> int:
        self._search_token += 1
        return self._search_token

    def _notificar(self, texto: str, cor: str = COR_BOTAO):
        self._set_status(texto, cor)
        try:
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(texto, color="white", weight=ft.FontWeight.W_600),
                    bgcolor=cor,
                    duration=2800,
                )
            )
        except Exception:
            pass

    def _set_status(self, texto: str, cor: str = COR_TEXTO_FRACO, carregando: bool = False):
        self.lbl_status.value = texto
        self.lbl_status.color = cor
        self.progress_bar.visible = carregando
        try:
            self.page.update()
        except Exception:
            pass

    async def _abrir_url(self, url: str):
        if not url:
            return
        try:
            await self.url_launcher.launch_url(url)
        except Exception:
            webbrowser.open(url)

    def _abrir_dialogo(self, titulo, conteudo, acoes=None, fechar="Fechar", cor_titulo="white", **kwargs):
        """Abre um AlertDialog no padrão do app. "Cancelar" fica à esquerda das ações e "Fechar" à direita."""
        acoes = list(acoes or [])
        # Coluna rolável dentro do diálogo esticava o diálogo até a altura da tela; o próprio
        # AlertDialog rolável cresce só até o tamanho do conteúdo e rola quando passa da tela.
        if isinstance(conteudo, ft.Column) and conteudo.scroll:
            conteudo.scroll = None
            kwargs.setdefault("scrollable", True)
        if fechar:
            btn = ft.TextButton(content=fechar, on_click=lambda e: self.page.pop_dialog())
            acoes = [btn, *acoes] if fechar == "Cancelar" else [*acoes, btn]
        dlg = ft.AlertDialog(
            inset_padding=ft.Padding.symmetric(horizontal=14, vertical=20),
            title=ft.Text(titulo, weight=ft.FontWeight.BOLD, color=cor_titulo, size=16) if isinstance(titulo, str) else titulo,
            content=conteudo,
            actions=acoes,
            **kwargs,
        )
        self.page.show_dialog(dlg)
        return dlg

    def _pill_pessoa(self, pessoa: dict):
        """Botão com o nome de um ator/diretor que abre a página da pessoa."""
        return self._pill_btn(
            pessoa.get("name", ""),
            "#1f2937",
            color=COR_DESTAQUE,
            height=28,
            on_click=(lambda e: self._abrir_pessoa(pessoa)) if pessoa.get("id") else None,
        )

    @staticmethod
    def _miniatura(poster_path, emoji="🎬"):
        if poster_path:
            return ft.Image(src=src_imagem(poster_path), width=52, height=78, fit=ft.BoxFit.COVER, border_radius=6)
        return ft.Container(
            width=52, height=78, bgcolor=COR_BORDA, border_radius=6, alignment=ft.Alignment.CENTER, content=ft.Text(emoji, size=20)
        )

    @staticmethod
    def _poster_grande(src):
        """Pôster 180x270 do detalhe (src pode ser URL ou bytes já baixados)."""
        if src:
            return ft.Image(src=src, width=180, height=270, fit=ft.BoxFit.COVER, border_radius=12)
        return _card(
            width=180,
            height=270,
            border_radius=12,
            alignment=ft.Alignment.CENTER,
            content=ft.Text("Sem pôster", color=COR_TEXTO_FRACO),
        )

    @staticmethod
    def _chip_relacionado(titulo, nota, on_click):
        """Cartãozinho de filme/série parecido, com título e nota."""
        return _card(
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=7),
            ink=True,
            on_click=on_click,
            content=ft.Row(
                tight=True,
                spacing=6,
                controls=[
                    ft.Text((titulo or "Sem título")[:24], color="white", weight=ft.FontWeight.BOLD, size=12, max_lines=1),
                    ft.Text(f"★ {nota or 0:.1f}", color="#f0c040", weight=ft.FontWeight.BOLD, size=12),
                ],
            ),
        )

    def _pill_btn(self, texto: str, bgcolor: str, color: str = "white", on_click=None, height: int = 32, url: str = None, disabled: bool = False):
        return ft.Button(
            content=ft.Text(texto, size=12, weight=ft.FontWeight.W_600, color=color),
            bgcolor=bgcolor,
            color=color,
            height=height,
            disabled=disabled,
            url=url,
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=12, vertical=0),
                visual_density=ft.VisualDensity.COMPACT,
            ),
            on_click=on_click,
        )

    def _construir_ui(self):
        # Barra de busca compacta em linha única
        self.entry_busca = ft.TextField(
            hint_text="Buscar filme no TMDB...",
            value="",
            expand=True,
            height=40,
            bgcolor=COR_CARD,
            color="white",
            cursor_color="white",
            text_size=13,
            border_radius=20,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            prefix_icon=ft.Icons.SEARCH,
            on_submit=lambda e: self._on_enter_busca(),
            on_change=self._on_key_release_busca,
        )

        btn_buscar = ft.IconButton(
            icon=ft.Icons.SEARCH,
            bgcolor=COR_BOTAO,
            icon_color="white",
            icon_size=18,
            width=38,
            height=38,
            tooltip="Buscar",
            on_click=lambda e: self.buscar(manual=True),
        )

        self.btn_filtros = ft.IconButton(
            icon=ft.Icons.TUNE,
            bgcolor=COR_CARD,
            icon_color=COR_DESTAQUE,
            icon_size=18,
            width=38,
            height=38,
            tooltip="Filtros avançados",
            on_click=lambda e: self._toggle_filtros(),
        )

        btn_api = ft.IconButton(
            icon=ft.Icons.KEY,
            icon_color=COR_TEXTO_FRACO,
            icon_size=18,
            width=36,
            height=36,
            tooltip="Configurar ou trocar sua API Key do TMDB",
            on_click=lambda e: self._abrir_dialog_api_key(obrigatorio=False),
        )

        esp_atual = especial_ativo()
        atalhos_sazonais = (
            [
                self._pill_btn(
                    f"{esp_atual['emoji']} {esp_atual['titulo']}",
                    esp_atual["cor"],
                    on_click=lambda e: self._abrir_especial(esp_atual),
                )
            ]
            if esp_atual
            else []
        )

        # Atalhos rápidos em linha única horizontal rolável (sem quebrar em 3 linhas!)
        barra_atalhos = ft.Row(
            controls=[
                *atalhos_sazonais,
                self._pill_btn(
                    "🗓️ Em Breve",
                    "#0284c7",
                    on_click=lambda e: self._show_cinema(
                        "upcoming", "🗓️ Próximas Estreias nos Cinemas (Brasil)", "próximas estreias no Brasil"
                    ),
                ),
                self._pill_btn("✨ Para Você", COR_RECOMENDA, on_click=lambda e: self._show_recomendacoes()),
                self._pill_btn("🎂 Máquina do Tempo", "#ec4899", on_click=lambda e: self._abrir_maquina_do_tempo()),
                self._pill_btn("🎭 Conexão 2x", "#8b5cf6", on_click=lambda e: self._abrir_conexao_dupla()),
                self._pill_btn("🎮 Quiz", "#06b6d4", on_click=lambda e: self._abrir_quiz()),
                self._pill_btn("📅 Especiais", "#475569", on_click=lambda e: self._abrir_dialog_especiais()),
            ],
            scroll=ft.ScrollMode.AUTO,
            wrap=False,
            spacing=6,
        )

        # Barra de filtro rápido por Streaming no Brasil (Feature 2)
        self._streamings_lista = [("", "📺 Todos", COR_DESTAQUE), *STREAMINGS_BR]
        self.btns_streaming = {}
        controles_streaming = []
        for pid, pnome, pcor in self._streamings_lista:
            ativo = (pid == self.streaming_filtro_id)
            btn_s = self._pill_btn(
                pnome,
                pcor if ativo else COR_CARD,
                color="white" if ativo else COR_TEXTO,
                height=28,
                on_click=lambda e, p_id=pid, p_nm=pnome, p_cr=pcor: self._filtrar_por_streaming(p_id, p_nm, p_cr),
            )
            self.btns_streaming[pid] = (btn_s, pcor)
            controles_streaming.append(btn_s)

        barra_streamings = ft.Row(
            controls=controles_streaming,
            scroll=ft.ScrollMode.AUTO,
            wrap=False,
            spacing=6,
        )

        # Painel de filtros avançados (expansível)
        self.entry_ano = ft.TextField(
            label="Ano",
            hint_text="2024",
            width=90,
            height=42,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            keyboard_type=ft.KeyboardType.NUMBER,
            content_padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        )
        self.entry_nota_min = ft.TextField(
            label="Nota mín.",
            hint_text="7.0",
            width=95,
            height=42,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            keyboard_type=ft.KeyboardType.NUMBER,
            content_padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        )
        self.genero_dropdown = ft.Dropdown(
            label="Gênero",
            width=165,
            value="",
            options=[ft.DropdownOption(key="", text="Todos os gêneros")],
            text_size=12,
        )
        self.entry_pessoa = ft.TextField(
            label="Diretor ou Ator",
            hint_text="Ex: Christopher Nolan",
            width=190,
            height=42,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            content_padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            on_submit=lambda e: self._buscar_avancada(),
        )

        self.filtros_container = _card(
            visible=False,
            padding=10,
            content=ft.Column(
                tight=True,
                spacing=8,
                controls=[
                    ft.Text("📺 Onde assistir", color=COR_TEXTO_FRACO, size=12, weight=ft.FontWeight.BOLD),
                    barra_streamings,
                    ft.Row(
                        controls=[self.entry_ano, self.entry_nota_min, self.genero_dropdown],
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                    ),
                    ft.Row(
                        controls=[
                            self.entry_pessoa,
                            self._pill_btn(
                                "🔍 Aplicar",
                                COR_BOTAO,
                                height=36,
                                on_click=lambda e: self._buscar_avancada(),
                            ),
                            self._pill_btn(
                                "Limpar",
                                COR_BORDA,
                                color=COR_TEXTO,
                                height=36,
                                on_click=lambda e: self._limpar_filtros(),
                            ),
                        ],
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
            ),
        )

        self.progress_bar = ft.ProgressBar(color=COR_DESTAQUE, bgcolor=COR_BORDA, visible=False, bar_height=3)

        self.header_container = ft.Container(
            padding=ft.Padding.only(left=12, right=12, top=8, bottom=4),
            bgcolor=COR_BG,
            content=ft.Column(
                tight=True,
                spacing=6,
                controls=[
                    ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.MOVIE, color=COR_DESTAQUE, size=22),
                            self.entry_busca,
                            btn_buscar,
                            self.btn_filtros,
                            btn_api,
                        ],
                    ),
                    barra_atalhos,
                    self.filtros_container,
                    self.progress_bar,
                ],
            ),
        )

        self.lbl_status = ft.Text(
            value="Pronto.",
            size=11,
            color=COR_TEXTO_FRACO,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        # Construção das 3 telas principais
        self._build_lista_view()
        self._build_detalhe_view()
        self._build_favoritos_view()
        self._build_series_views()
        self._build_pessoa_view()

        self.body_stack = ft.Container(
            expand=True,
            padding=ft.Padding.symmetric(horizontal=12),
            content=self.lista_view,
        )

        self.page.navigation_bar = ft.NavigationBar(
            selected_index=0,
            bgcolor=COR_CARD,
            indicator_color="#1f2937",
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.SEARCH, label="Explorar"),
                ft.NavigationBarDestination(icon=ft.Icons.LOCAL_FIRE_DEPARTMENT, label="Em Alta"),
                ft.NavigationBarDestination(icon=ft.Icons.THEATERS, label="Cinemas"),
                ft.NavigationBarDestination(icon=ft.Icons.LIVE_TV, label="Séries"),
                ft.NavigationBarDestination(icon=ft.Icons.FAVORITE, label="Favoritos"),
            ],
        )

        self.page.add(
            ft.SafeArea(
                expand=True,
                content=ft.Column(
                    expand=True,
                    spacing=0,
                    controls=[
                        self.header_container,
                        self.body_stack,
                    ],
                ),
            )
        )

    def _on_nav_change(self, e):
        idx = self.page.navigation_bar.selected_index
        if idx == 0:
            self._show_view("lista")
        elif idx == 1:
            self._show_trending()
        elif idx == 2:
            self._show_cinema("now_playing", "🍿 Em Cartaz nos Cinemas (Brasil)", "filmes em cartaz no Brasil")
        elif idx == 3:
            self._show_series()
        elif idx == 4:
            self._show_favoritos()

    def _build_lista_view(self):
        self.lbl_lista_titulo = ft.Text(
            value="Explore ou busque um filme acima",
            size=14,
            weight=ft.FontWeight.BOLD,
            color="white",
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
        self.lista_items = ft.ListView(
            expand=True,
            spacing=8,
            padding=ft.Padding.only(bottom=12),
        )
        self.lista_view = ft.Column(
            expand=True,
            spacing=6,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[self.lbl_lista_titulo, self.lbl_status],
                ),
                self.lista_items,
            ],
        )

    def _build_detalhe_view(self):
        self.detalhe_scroll = ft.ListView(
            expand=True,
            spacing=10,
            padding=ft.Padding.only(top=8, bottom=16),
        )
        self.detalhe_view = ft.Column(
            expand=True,
            spacing=0,
            controls=[self.detalhe_scroll],
        )

    def _build_favoritos_view(self):
        self.lbl_favoritos_titulo = ft.Text(
            value="Meus Filmes",
            size=15,
            weight=ft.FontWeight.BOLD,
            color="white",
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )

        self.ordenacao_dropdown = ft.Dropdown(
            label="Ordenar por",
            width=145,
            value="Data de adição",
            options=[ft.DropdownOption(key=k, text=k) for k in self._ordenacao_map.keys()],
            text_size=12,
            on_select=lambda e: self._atualizar_lista_favoritos(),
        )

        self.entry_busca_fav = ft.TextField(
            hint_text="Filtrar por nome, nota ou etiqueta...",
            prefix_icon=ft.Icons.SEARCH,
            expand=True,
            height=38,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            border_radius=18,
            content_padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            on_change=lambda e: self._atualizar_lista_favoritos(),
        )

        self.etiqueta_fav_dropdown = ft.Dropdown(
            label="Etiqueta",
            width=135,
            value="Todas",
            options=[ft.DropdownOption(key="Todas", text="Todas")],
            text_size=12,
            on_select=lambda e: self._atualizar_lista_favoritos(),
        )

        self.fav_filtros_container = _card(
            visible=False,
            padding=8,
            content=ft.Column(
                tight=True,
                spacing=8,
                controls=[
                    ft.Row(controls=[self.entry_busca_fav]),
                    ft.Row(
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            self.etiqueta_fav_dropdown,
                            self.ordenacao_dropdown,
                        ],
                    ),
                ],
            ),
        )

        def _toggle_fav_filtros(e):
            self.fav_filtros_container.visible = not self.fav_filtros_container.visible
            self.page.update()

        btn_toggle_fav_filtros = self._pill_btn(
            "🔍 Filtrar",
            COR_CARD,
            color=COR_DESTAQUE,
            height=28,
            on_click=_toggle_fav_filtros,
        )

        self.btns_filtro_fav = {}
        botoes_status = []
        for chave, texto in [
            ("todos", "Todos"),
            ("nao_assistidos", "○ Quero Ver"),
            ("assistidos", "✓ Assistidos"),
        ]:
            btn = self._pill_btn(
                texto,
                COR_DESTAQUE if chave == "todos" else COR_BORDA,
                color="white" if chave == "todos" else COR_TEXTO,
                height=30,
                on_click=lambda e, k=chave: self._definir_filtro_favoritos(k),
            )
            self.btns_filtro_fav[chave] = btn
            botoes_status.append(btn)

        acoes_favoritos = ft.Row(
            spacing=6,
            scroll=ft.ScrollMode.AUTO,
            controls=[
                self._pill_btn("🧰 Ferramentas", "#7c3aed", on_click=lambda e: self._abrir_ferramentas()),
                self._pill_btn("📚 Listas", "#4c1d95", on_click=lambda e: self._abrir_minhas_listas()),
                self._pill_btn("🎲 Sorteio", COR_DESTAQUE, on_click=lambda e: self._filme_aleatorio()),
                self._pill_btn("🔔 Lembretes", "#b45309", on_click=lambda e: self._abrir_lembretes()),
            ],
        )

        barra_status_fav = ft.Row(
            scroll=ft.ScrollMode.AUTO,
            wrap=False,
            spacing=6,
            controls=botoes_status,
        )

        self.favoritos_items = ft.ListView(
            expand=True,
            spacing=8,
            padding=ft.Padding.only(bottom=14),
        )

        self.favoritos_view = ft.Column(
            expand=True,
            spacing=6,
            controls=[
                ft.Container(
                    padding=ft.Padding.only(top=8),
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[self.lbl_favoritos_titulo, btn_toggle_fav_filtros],
                    ),
                ),
                acoes_favoritos,
                barra_status_fav,
                self.fav_filtros_container,
                self.favoritos_items,
            ],
        )

    def _show_view(self, view_name: str):
        self.current_view = view_name
        self.header_container.visible = (view_name == "lista")
        if view_name == "lista":
            self.body_stack.content = self.lista_view
        elif view_name == "detalhe":
            self.body_stack.content = self.detalhe_view
        elif view_name == "favoritos":
            self.body_stack.content = self.favoritos_view
            self.page.navigation_bar.selected_index = 4
        elif view_name == "series":
            self.body_stack.content = self.series_view
            self.page.navigation_bar.selected_index = 3
        elif view_name == "serie_detalhe":
            self.body_stack.content = self.serie_detalhe_view
            self.page.navigation_bar.selected_index = 3
        elif view_name == "pessoa":
            self.body_stack.content = self.pessoa_view
        try:
            self.page.update()
        except Exception:
            pass

    def _voltar(self):
        if self.view_anterior == "pessoa" and self._pessoa_atual:
            self._show_view("pessoa")
        elif self.view_anterior == "favoritos":
            self._show_favoritos()
        else:
            self.page.navigation_bar.selected_index = 0
            self._show_view("lista")

    def _toggle_filtros(self):
        self.filtros_container.visible = not self.filtros_container.visible
        self.page.update()

    def _limpar_filtros(self):
        self.entry_ano.value = ""
        self.entry_nota_min.value = ""
        self.genero_dropdown.value = ""
        self.entry_pessoa.value = ""
        self.page.update()

    # --- Configuração da API Key ---

    def _abrir_dialog_api_key(self, obrigatorio=False):
        campo_key = ft.TextField(
            label="Chave da API (v3 auth)",
            value=api_key(),
            bgcolor=COR_BG,
            color="white",
            autofocus=True,
        )
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        async def _confirmar(e):
            chave = (campo_key.value or "").strip()
            if not chave:
                lbl_erro.value = "Digite uma API Key válida!"
                lbl_erro.visible = True
                self.page.update()
                return
            try:
                resp = await asyncio.to_thread(
                    requests.get,
                    f"{BASE_URL}/configuration",
                    params={"api_key": chave},
                    timeout=10,
                )
                if resp.status_code == 401:
                    lbl_erro.value = "O TMDB recusou essa chave. Confira sua 'Chave da API (v3 auth)'."
                    lbl_erro.visible = True
                    self.page.update()
                    return
            except requests.RequestException:
                pass

            _salvar_api_key(chave)
            self.page.pop_dialog()
            self.page.run_thread(self._carregar_generos_bg)
            self._notificar("🔑 API Key salva com sucesso!", COR_BOTAO)
            if not self.resultados:
                self._show_trending()

        acoes = [
            ft.Button(
                content="Confirmar",
                bgcolor=COR_BOTAO,
                color="white",
                on_click=_confirmar,
            )
        ]
        if not obrigatorio:
            acoes.insert(
                0,
                ft.TextButton(
                    content="Cancelar",
                    on_click=lambda e: self.page.pop_dialog(),
                ),
            )

        self._abrir_dialogo(
            "🎬 Chave da API TMDB",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Text(
                        "Para usar o app, informe sua própria API Key gratuita do TMDB.",
                        color=COR_TEXTO,
                        size=12,
                    ),
                    self._pill_btn(
                        "👉 Pegar chave no site do TMDB",
                        COR_BORDA,
                        color=COR_DESTAQUE,
                        height=32,
                        url="https://www.themoviedb.org/settings/api",
                    ),
                    campo_key,
                    lbl_erro,
                ],
            ),
            acoes=acoes,
            fechar=None,
            cor_titulo=COR_DESTAQUE,
            modal=obrigatorio,
        )

    # --- Carregamento de Gêneros e Validação de Filtros ---

    def _carregar_generos_bg(self):
        if not api_key():
            return
        try:
            generos = obter_generos()
            mapa = {g["name"]: g["id"] for g in generos}
            self._generos_map = mapa
            _GENEROS_POR_ID.update({gid: nome for nome, gid in mapa.items()})
            self.genero_dropdown.options = [ft.DropdownOption(key="", text="Todos os gêneros")] + [
                ft.DropdownOption(key=g["name"], text=g["name"]) for g in generos
            ]
            self.page.update()
        except Exception:
            pass

    def _obter_genero_selecionado(self):
        nome = self.genero_dropdown.value
        return self._generos_map.get(nome) if nome else None

    def _ler_e_validar_filtros(self, mostrar_aviso=True):
        ano_str = (self.entry_ano.value or "").strip()
        nota_str = (self.entry_nota_min.value or "").strip()
        genero_id = self._obter_genero_selecionado()

        ano_int = None
        if ano_str:
            try:
                ano_int = int(ano_str)
                if not (1880 <= ano_int <= 2100):
                    raise ValueError
            except ValueError:
                if mostrar_aviso:
                    self._notificar("Digite um ano válido (ex: 2024)!", COR_FAVORITO)
                return False, None, None, None

        nota_float = None
        if nota_str:
            try:
                nota_float = float(nota_str.replace(",", "."))
                if not (0 <= nota_float <= 10):
                    raise ValueError
            except ValueError:
                if mostrar_aviso:
                    self._notificar("A nota mínima deve ser um número entre 0 e 10!", COR_FAVORITO)
                return False, None, None, None

        return True, ano_int, nota_float, genero_id

    # --- Lógica de Busca, Filtros, Em Alta, Cinemas e Recomendações ---

    def _on_key_release_busca(self, e):
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()
        self._debounce_timer = threading.Timer(0.4, lambda: self.page.run_thread(self.buscar, False))
        self._debounce_timer.daemon = True
        self._debounce_timer.start()

    def _on_enter_busca(self):
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()
            self._debounce_timer = None
        self.buscar(manual=True)

    def _atualizar_estilo_streaming(self, prov_id: str):
        self.streaming_filtro_id = prov_id
        for pid, (btn, cor_ativa) in self.btns_streaming.items():
            ativo = (pid == prov_id)
            btn.bgcolor = cor_ativa if ativo else COR_CARD
            btn.color = "white" if ativo else COR_TEXTO
            if isinstance(btn.content, ft.Text):
                btn.content.color = "white" if ativo else COR_TEXTO

    def _filtrar_por_streaming(self, prov_id: str, nome_prov: str, cor_prov: str):
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        self._atualizar_estilo_streaming(prov_id)
        self._contexto_raiox = None
        if not prov_id:
            self._show_trending()
            return

        valido, ano_int, nota_float, genero_id = self._ler_e_validar_filtros(mostrar_aviso=False)
        if not valido:
            ano_int = nota_float = genero_id = None

        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 0
        self._set_status(f"Carregando {nome_prov}...", cor_prov, carregando=True)

        def _exec():
            try:
                params = {
                    "sort_by": "popularity.desc",
                    "watch_region": "BR",
                    "with_watch_providers": prov_id,
                }
                if ano_int is not None:
                    params["primary_release_year"] = ano_int
                if nota_float is not None:
                    params["vote_average.gte"] = nota_float
                if genero_id is not None:
                    params["with_genres"] = genero_id

                data = _api_get("/discover/movie", params)
                resultados = data.get("results", [])
                paginacao = {
                    "endpoint": "/discover/movie",
                    "params": params,
                    "page": data.get("page", 1),
                    "total_pages": data.get("total_pages", 1),
                    "nota_float": None,
                    "genero_id": None,
                    "label": f"{nome_prov} (Brasil)",
                }
                if self._search_token == token:
                    self._on_busca_sucesso(f"{nome_prov} (Brasil)", resultados, paginacao)
            except Exception as e:
                self._tratar_erro(e, f"Erro ao filtrar {nome_prov}.", token=token)

        self.page.run_thread(_exec)

    def buscar(self, manual=False):
        if not api_key():
            self._set_status("Chave de API não configurada. Clique no ícone 🔑.", COR_FAVORITO)
            if manual:
                self._abrir_dialog_api_key(obrigatorio=False)
            return

        query = (self.entry_busca.value or "").strip()
        valido, ano_int, nota_float, genero_id = self._ler_e_validar_filtros(mostrar_aviso=manual)
        if not valido:
            return

        tem_filtros = (
            (ano_int is not None)
            or (nota_float is not None)
            or (genero_id is not None)
            or bool(self.streaming_filtro_id)
        )
        if not query and not tem_filtros:
            if manual:
                self._notificar("Digite o nome de um filme, escolha um streaming ou use os filtros!", COR_FAVORITO)
            return

        self._contexto_raiox = None
        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 0
        self._set_status("Buscando...", COR_DESTAQUE, carregando=True)
        self.page.run_thread(
            self._executar_busca_bg, token, query, ano_int, nota_float, genero_id, tem_filtros
        )

    def _executar_busca_bg(self, token, query, ano_int, nota_float, genero_id, tem_filtros):
        try:
            endpoint = "/search/movie" if query else "/discover/movie"
            params = {"query": query} if query else {"sort_by": "popularity.desc"}
            if ano_int is not None:
                params["primary_release_year"] = ano_int
            if not query:
                if nota_float is not None:
                    params["vote_average.gte"] = nota_float
                if genero_id is not None:
                    params["with_genres"] = genero_id
                if self.streaming_filtro_id:
                    params["watch_region"] = "BR"
                    params["with_watch_providers"] = self.streaming_filtro_id
            data = _api_get(endpoint, params)
            resultados = (
                _filtrar_filmes(data.get("results", []), nota_min=nota_float, genero_id=genero_id)
                if query
                else data.get("results", [])
            )

            label = query if query else "Filtros"
            paginacao = {
                "endpoint": endpoint,
                "params": params,
                "page": data.get("page", 1),
                "total_pages": data.get("total_pages", 1),
                "nota_float": nota_float if (query and tem_filtros) else None,
                "genero_id": genero_id if (query and tem_filtros) else None,
                "label": label,
            }
            if self._search_token == token:
                self._on_busca_sucesso(label, resultados, paginacao)
        except Exception as e:
            self._tratar_erro(e, "Erro ao conectar na API.", token=token)

    def _buscar_avancada(self):
        pessoa = (self.entry_pessoa.value or "").strip()
        valido, ano_int, nota_float, genero_id = self._ler_e_validar_filtros(mostrar_aviso=True)
        if not valido:
            return

        if pessoa:
            self.filtros_container.visible = False
            token = self._next_search_token()
            self.page.navigation_bar.selected_index = 0
            self._set_status(f"Buscando filmografia de '{pessoa}'...", COR_DESTAQUE, carregando=True)

            def _exec():
                try:
                    resultados = _filtrar_filmes(buscar_por_pessoa(pessoa), ano_int, nota_float, genero_id)
                    if self._search_token == token:
                        self._contexto_raiox = {
                            "nome": pessoa,
                            "tipo": "Filmografia",
                        }
                        self._filtro_raiox = "todos"
                        self._on_busca_sucesso(f"🎬 {pessoa}", resultados)
                except Exception as e:
                    self._tratar_erro(e, f"Erro ao buscar filmes de {pessoa}.", token=token)

            self.page.run_thread(_exec)
            return

        if ano_int is None and nota_float is None and genero_id is None and not self.streaming_filtro_id:
            self._notificar("Preencha pelo menos um filtro ou digite um diretor/ator!", COR_FAVORITO)
            return

        self.filtros_container.visible = False
        self.buscar(manual=True)

    def _buscar_por_nome_pessoa(self, nome_pessoa: str):
        if not nome_pessoa or nome_pessoa == "Desconhecido":
            return
        self.entry_pessoa.value = nome_pessoa
        self.entry_ano.value = ""
        self.entry_nota_min.value = ""
        self.genero_dropdown.value = ""
        self._buscar_avancada()

    def _show_trending(self):
        self._contexto_raiox = None
        self._atualizar_estilo_streaming("")
        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 1
        self._set_status("Carregando filmes em alta...", COR_TRENDING, carregando=True)
        self.page.run_thread(self._executar_trending_bg, token)

    def _executar_trending_bg(self, token):
        try:
            resultados = _api_get("/trending/movie/week").get("results", [])
            if self._search_token == token:
                self._on_lista_especial(resultados, "🔥 Filmes em Alta da Semana", "filmes em alta")
        except Exception as e:
            self._tratar_erro(e, "Erro ao carregar filmes em alta.", token=token)

    def _show_cinema(self, endpoint_tipo, titulo, descricao):
        self._contexto_raiox = None
        self._atualizar_estilo_streaming("")
        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 2
        self._set_status(f"Carregando {descricao}...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                resultados = _api_get(f"/movie/{endpoint_tipo}", {"region": "BR"}).get("results", [])
                if endpoint_tipo == "upcoming":
                    hoje = datetime.now().strftime("%Y-%m-%d")
                    futuros = [f for f in resultados if (f.get("release_date") or "") >= hoje]
                    resultados = sorted(futuros or resultados, key=lambda f: f.get("release_date") or "9999")
                if self._search_token == token:
                    self._on_lista_especial(resultados, titulo, descricao)
            except Exception as e:
                self._tratar_erro(e, f"Erro ao carregar {descricao}.", token=token)

        self.page.run_thread(_exec)

    def _show_recomendacoes(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Favorite alguns filmes (e dê notas!) para receber recomendações.", COR_RECOMENDA)
            return
        self._contexto_raiox = None
        self._atualizar_estilo_streaming("")
        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 0
        self._set_status("✨ Analisando seus gostos...", COR_RECOMENDA, carregando=True)

        def _exec():
            try:
                resultados = buscar_recomendacoes(favoritos)
                if self._search_token == token:
                    self._on_lista_especial(
                        resultados, "✨ Recomendados para Você", "recomendações com base nos seus favoritos"
                    )
            except Exception as e:
                self._tratar_erro(e, "Erro ao gerar recomendações.", token=token)

        self.page.run_thread(_exec)

    def _abrir_colecao(self):
        if not self.colecao_atual or not self.colecao_atual.get("id"):
            return
        col_id = self.colecao_atual["id"]
        col_nome = self.colecao_atual.get("name", "Coleção")
        token = self._next_search_token()
        self._set_status(f"🎬 Carregando saga '{col_nome}'...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                partes = _api_get(f"/collection/{col_id}").get("parts", [])
                partes.sort(key=lambda f: f.get("release_date") or "9999")
                if self._search_token == token:
                    self._contexto_raiox = {
                        "nome": col_nome,
                        "tipo": "Saga / Coleção",
                    }
                    self._filtro_raiox = "todos"
                    self._on_lista_especial(partes, f"🎬 {col_nome}", f"filmes em '{col_nome}'")
            except Exception as e:
                self._tratar_erro(e, f"Erro ao carregar a coleção '{col_nome}'.", token=token)

        self.page.run_thread(_exec)

    def _on_lista_especial(self, resultados, titulo, descricao):
        self.resultados = resultados
        self._busca_paginacao = None
        if not resultados:
            self._set_status("0 filmes", COR_FAVORITO)
            return
        self._mostrar_lista(titulo)
        self._set_status(f"{len(resultados)} filmes")

    def _on_busca_sucesso(self, query, resultados, paginacao=None):
        self.resultados = resultados
        self._busca_paginacao = paginacao
        if not self.resultados:
            self.lista_items.controls = [
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(f'Nenhum filme encontrado para "{query}".', color=COR_TEXTO_FRACO, size=14),
                )
            ]
            self._show_view("lista")
            self._set_status("0 resultados", COR_FAVORITO)
            return
        if (
            len(self.resultados) == 1
            and not self._contexto_raiox
            and (not paginacao or paginacao.get("total_pages", 1) <= 1)
        ):
            self._carregar_detalhes(self.resultados[0])
        else:
            self._mostrar_lista(query if self._contexto_raiox else f'Resultados: "{query}"')
        self._set_status(f"{len(self.resultados)} filmes")

    def _carregar_mais_resultados(self):
        if not self._busca_paginacao:
            return
        pag = self._busca_paginacao
        prox_pagina = pag["page"] + 1
        if prox_pagina > pag["total_pages"]:
            return

        token = self._search_token
        self._set_status(f"Pág. {prox_pagina}...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                params = {**pag["params"], "page": prox_pagina}
                data = _api_get(pag["endpoint"], params)
                novos = _filtrar_filmes(
                    data.get("results", []),
                    nota_min=pag.get("nota_float"),
                    genero_id=pag.get("genero_id"),
                )
                if self._search_token == token:
                    pag["page"] = prox_pagina
                    ids_existentes = {f.get("id") for f in self.resultados}
                    self.resultados.extend(f for f in novos if f.get("id") not in ids_existentes)
                    self._mostrar_lista(f'Resultados: "{pag["label"]}"')
                    self._set_status(f"{len(self.resultados)} filmes (pág. {prox_pagina})")
            except Exception as e:
                self._tratar_erro(e, "Erro ao carregar mais resultados.", token=token)

        self.page.run_thread(_exec)

    # --- Renderização de Cards de Filmes ---

    def _criar_card_filme(self, filme: dict, index: int, de_favoritos: bool = False):
        fav_salvo = _obter_fav(filme.get("id")) or {}
        dados = {**filme, **fav_salvo}
        data_ano = (dados.get("release_date") or "")[:4] or "—"
        nota_tmdb = dados.get("vote_average", 0)
        nota_pessoal = dados.get("nota_pessoal")
        comentario = dados.get("comentario_pessoal", "")
        etiquetas = dados.get("etiquetas") or []
        assistido = dados.get("assistido", False)
        thumb = self._miniatura(dados.get("poster_path"))

        badges = [
            ft.Container(
                bgcolor="#1f2937",
                border_radius=6,
                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                content=ft.Text(f"★ {nota_tmdb:.1f}", color="#f0c040", size=12, weight=ft.FontWeight.BOLD),
            )
        ]
        if nota_pessoal is not None:
            badges.append(
                ft.Container(
                    bgcolor="#2d2305",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                    content=ft.Text(
                        f"⭐ {nota_pessoal:.1f}", color=COR_NOTA_PESSOAL, size=12, weight=ft.FontWeight.BOLD
                    ),
                )
            )
        for tag in etiquetas[:2]:
            badges.append(
                ft.Container(
                    bgcolor="#2e1065",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                    content=ft.Text(f"🏷️ {tag}", color="#c084fc", size=11, weight=ft.FontWeight.W_600),
                )
            )

        if de_favoritos:
            badges.append(
                self._pill_btn(
                    "✓ Assistido" if assistido else "○ Assistir",
                    COR_ASSISTIDO if assistido else COR_BORDA,
                    color="white" if assistido else COR_TEXTO,
                    height=26,
                    on_click=lambda e, fid=dados.get("id"): self._on_toggle_assistido(fid),
                )
            )
        elif fav_salvo:
            badges.append(
                ft.Container(
                    bgcolor="#064e3b" if assistido else "#1e293b",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                    content=ft.Text(
                        "✓ Visto" if assistido else "♡ Na Lista",
                        color="#4ade80" if assistido else COR_DESTAQUE,
                        size=11,
                        weight=ft.FontWeight.BOLD,
                    ),
                )
            )

        overview = (dados.get("overview") or "").strip()
        short_ov = overview[:120] + ("..." if len(overview) > 120 else "")

        col_info = [
            ft.Text(
                f"{index}. {dados.get('title', 'Sem título')} ({data_ano})",
                color=COR_TEXTO_FRACO if (de_favoritos and assistido) else "white",
                weight=ft.FontWeight.BOLD,
                size=14,
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            ft.Row(spacing=6, run_spacing=4, wrap=True, controls=badges),
        ]

        if short_ov:
            col_info.append(
                ft.Text(
                    short_ov,
                    color=COR_TEXTO_FRACO,
                    size=12,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                )
            )
        if comentario:
            short_com = comentario[:90] + ("..." if len(comentario) > 90 else "")
            col_info.append(
                ft.Text(f'💬 "{short_com}"', color=COR_DESTAQUE, size=11, italic=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
            )

        return _card(
            padding=10,
            ink=True,
            on_click=lambda e, f=dados, fav=de_favoritos: self._carregar_detalhes(f, de_favoritos=fav),
            content=ft.Row(
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[
                    thumb,
                    ft.Column(expand=True, spacing=4, controls=col_info),
                ],
            ),
        )

    def _definir_filtro_raiox(self, modo: str, titulo: str):
        self._filtro_raiox = modo
        self._mostrar_lista(titulo)

    def _construir_card_raiox(self, titulo_lista: str):
        ctx = self._contexto_raiox
        if not ctx or not self.resultados:
            return None

        favoritos = carregar_favoritos()
        mapa_fav = {f.get("id"): f for f in favoritos if isinstance(f, dict) and f.get("id")}
        total = len(self.resultados)
        vistos = [f for f in self.resultados if mapa_fav.get(f.get("id"), {}).get("assistido")]
        na_lista = [
            f
            for f in self.resultados
            if f.get("id") in mapa_fav and not mapa_fav.get(f.get("id"), {}).get("assistido")
        ]
        notas_p = [
            mapa_fav[f["id"]]["nota_pessoal"]
            for f in self.resultados
            if f.get("id") in mapa_fav and mapa_fav[f["id"]].get("nota_pessoal") is not None
        ]
        pct = (len(vistos) / total * 100) if total else 0
        media_str = f" • ⭐ Sua média: {sum(notas_p) / len(notas_p):.1f}" if notas_p else ""

        f_atual = self._filtro_raiox
        return ft.Container(
            bgcolor="#111827",
            border=ft.Border.all(1, COR_DESTAQUE),
            border_radius=10,
            padding=10,
            content=ft.Column(
                tight=True,
                spacing=6,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(
                                f"🎬 Raio-X {ctx.get('tipo', '')}: {ctx.get('nome', '')}",
                                color="white",
                                weight=ft.FontWeight.BOLD,
                                size=13,
                                expand=True,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.Text(
                                f"{len(vistos)}/{total} ({pct:.0f}%)",
                                color="#4ade80" if vistos else COR_DESTAQUE,
                                weight=ft.FontWeight.BOLD,
                                size=12,
                            ),
                        ],
                    ),
                    ft.ProgressBar(
                        value=len(vistos) / max(total, 1),
                        color="#4ade80",
                        bgcolor=COR_BG,
                        bar_height=7,
                    ),
                    ft.Text(
                        f"✓ {len(vistos)} assistido(s) • ♡ {len(na_lista)} na lista para ver{media_str}",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    ft.Row(
                        scroll=ft.ScrollMode.AUTO,
                        wrap=False,
                        spacing=6,
                        controls=[
                            self._pill_btn(
                                f"Todos ({total})",
                                COR_DESTAQUE if f_atual == "todos" else COR_BORDA,
                                color="white" if f_atual == "todos" else COR_TEXTO,
                                height=26,
                                on_click=lambda e: self._definir_filtro_raiox("todos", titulo_lista),
                            ),
                            self._pill_btn(
                                f"○ Falta Ver ({total - len(vistos)})",
                                COR_DESTAQUE if f_atual == "faltam" else COR_BORDA,
                                color="white" if f_atual == "faltam" else COR_TEXTO,
                                height=26,
                                on_click=lambda e: self._definir_filtro_raiox("faltam", titulo_lista),
                            ),
                            self._pill_btn(
                                f"✓ Já Vistos ({len(vistos)})",
                                COR_DESTAQUE if f_atual == "vistos" else COR_BORDA,
                                color="white" if f_atual == "vistos" else COR_TEXTO,
                                height=26,
                                on_click=lambda e: self._definir_filtro_raiox("vistos", titulo_lista),
                            ),
                        ],
                    ),
                ],
            ),
        )

    def _mostrar_lista(self, titulo: str):
        self.lbl_lista_titulo.value = titulo
        controles = []

        card_rx = self._construir_card_raiox(titulo)
        if card_rx is not None:
            controles.append(card_rx)

        lista_base = self.resultados
        if self._contexto_raiox and self._filtro_raiox != "todos":
            favoritos = carregar_favoritos()
            ids_vistos = {f.get("id") for f in favoritos if f.get("assistido")}
            if self._filtro_raiox == "faltam":
                lista_base = [f for f in self.resultados if f.get("id") not in ids_vistos]
            elif self._filtro_raiox == "vistos":
                lista_base = [f for f in self.resultados if f.get("id") in ids_vistos]

        if not lista_base and self._contexto_raiox:
            controles.append(
                ft.Container(
                    padding=24,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        "Nenhum filme neste filtro do Raio-X.",
                        color=COR_TEXTO_FRACO,
                        size=13,
                    ),
                )
            )
        else:
            controles.extend(
                self._criar_card_filme(f, i, de_favoritos=False) for i, f in enumerate(lista_base, 1)
            )

        if (
            self._busca_paginacao
            and self._busca_paginacao.get("page", 1) < self._busca_paginacao.get("total_pages", 1)
        ):
            pag = self._busca_paginacao
            controles.append(
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=8),
                    alignment=ft.Alignment.CENTER,
                    content=self._pill_btn(
                        f"➕ Carregar página {pag['page'] + 1} de {pag['total_pages']}",
                        COR_BORDA,
                        color="white",
                        height=36,
                        on_click=lambda e: self._carregar_mais_resultados(),
                    ),
                )
            )

        self.lista_items.controls = controles
        self._show_view("lista")

    # --- Detalhes do Filme ---

    def _carregar_detalhes(self, filme: dict, de_favoritos: bool = False):
        if not api_key():
            self._set_status("Chave de API não configurada.", COR_FAVORITO)
            self._abrir_dialog_api_key(obrigatorio=False)
            return

        self.view_anterior = "favoritos" if de_favoritos else ("pessoa" if self.current_view == "pessoa" else "lista")
        self._set_status("Carregando detalhes...", COR_DESTAQUE, carregando=True)

        movie_id = filme["id"]
        self._detail_token += 1
        token = self._detail_token

        def _exec():
            try:
                detalhes = _api_get(
                    f"/movie/{movie_id}",
                    {"append_to_response": "credits,videos,watch/providers,release_dates,similar"},
                )
                creditos = detalhes.get("credits", {})
                diretor = next(
                    (c["name"] for c in creditos.get("crew", []) if c.get("job") == "Director"),
                    "Desconhecido",
                )
                elenco = [c["name"] for c in creditos.get("cast", [])[:5] if c.get("name")]

                videos_pt = detalhes.get("videos", {}).get("results", [])
                videos_en = []
                if not extrair_url_trailer(videos_pt):
                    try:
                        videos_en = _api_get(f"/movie/{movie_id}/videos", {"language": "en-US"}).get("results", [])
                    except Exception:
                        pass
                trailer_url = extrair_url_trailer(videos_pt, videos_en)
                streaming_txt, streaming_link = extrair_onde_assistir_br(detalhes.get("watch/providers", {}))
                similares = detalhes.get("similar", {}).get("results", [])[:6]

                poster_data = baixar_imagem(filme.get("poster_path"))

                if self._detail_token == token:
                    self._aplicar_detalhes(
                        filme,
                        detalhes,
                        diretor,
                        elenco,
                        trailer_url,
                        streaming_txt,
                        streaming_link,
                        poster_data,
                        similares,
                    )
            except Exception as e:
                self._tratar_erro(e, "Erro ao carregar detalhes.", token=token, usar_detail_token=True)

        self.page.run_thread(_exec)

    def _aplicar_detalhes(
        self,
        filme,
        detalhes,
        diretor,
        elenco,
        trailer_url,
        streaming_txt,
        streaming_link,
        poster_data,
        similares,
    ):
        self.filme_atual = filme
        self.trailer_url = trailer_url
        self.streaming_url = streaming_link
        self.streaming_txt = streaming_txt
        self.colecao_atual = detalhes.get("belongs_to_collection")
        self.detalhes_atual = detalhes
        self.diretor_atual = diretor
        self.poster_bytes_atual = poster_data

        generos = [g["name"] for g in detalhes.get("genres", [])]
        duracao = detalhes.get("runtime")
        paises = [
            c.get("iso_3166_1")
            for c in detalhes.get("production_countries", [])
            if isinstance(c, dict) and c.get("iso_3166_1")
        ] or list(detalhes.get("origin_country") or [])
        filme["generos"] = generos
        if duracao:
            filme["duracao"] = duracao
        if paises:
            filme["paises"] = paises
        if eh_favorito(filme.get("id")):
            atualizar_favorito(filme.get("id"), generos=generos, duracao=duracao, paises=paises or None)

        self._reconstruir_detalhe_ui(similares)
        self._show_view("detalhe")
        self._set_status(filme.get("title", ""))

    def _reconstruir_detalhe_ui(self, similares=None):
        if not self.filme_atual or not self.detalhes_atual:
            return
        filme = self.filme_atual
        detalhes = self.detalhes_atual
        fid = filme.get("id")
        eh_fav = eh_favorito(fid)
        fav_dados = _obter_fav(fid) or {}

        ano = (filme.get("release_date") or "")[:4] or "—"
        duracao = detalhes.get("runtime")
        generos = [g["name"] for g in detalhes.get("genres", [])]
        cert_txt, cert_cor = extrair_classificacao_br(detalhes.get("release_dates"))

        orc = formatar_moeda_usd(detalhes.get("budget"))
        bil = formatar_moeda_usd(detalhes.get("revenue"))
        partes_fin = ([f"Orç: {orc}"] if orc else []) + ([f"Bilheteria: {bil}"] if bil else [])

        # Lembrete: só faz sentido para filme que ainda vai estrear ou que não está em nenhum streaming
        estreia_iso = data_estreia_br_iso(detalhes)
        vai_estrear = estreia_iso > date.today().isoformat()
        sem_streaming = not provedores_assinatura_br(detalhes.get("watch/providers"))
        tem_lembrete = obter_lembrete(fid) is not None
        btn_lembrete = self._pill_btn(
            "🔔 Lembrete ativo" if tem_lembrete else "🔔 Me avise",
            "#b45309" if tem_lembrete else COR_BORDA,
            color="white" if tem_lembrete else COR_TEXTO,
            height=34,
            on_click=lambda e: self._toggle_lembrete(estreia_iso, vai_estrear, sem_streaming),
        )
        btn_lembrete.visible = tem_lembrete or vai_estrear or sem_streaming
        vezes_cinema = sum(1 for s in carregar_sessoes_cinema() if s.get("id") == fid)

        # Barra de topo do detalhe em linha única horizontal rolável
        barra_topo = ft.Row(
            scroll=ft.ScrollMode.AUTO,
            wrap=False,
            spacing=6,
            controls=[
                self._pill_btn("← Voltar", COR_CARD, color="white", height=34, on_click=lambda e: self._voltar()),
                self._pill_btn(
                    "♥ Favoritado" if eh_fav else "♡ Favoritar",
                    COR_FAVORITO if eh_fav else COR_BORDA,
                    color="white" if eh_fav else COR_TEXTO,
                    height=34,
                    on_click=lambda e: self._toggle_favorito(),
                ),
                btn_lembrete,
                self._pill_btn("📚 Listas", "#4c1d95", height=34, on_click=lambda e: self._abrir_dialog_listas_filme()),
                self._pill_btn(
                    "▶ Trailer" if self.trailer_url else "Sem Trailer",
                    "#e11d48" if self.trailer_url else COR_BORDA,
                    color="white" if self.trailer_url else COR_TEXTO_FRACO,
                    height=34,
                    disabled=not bool(self.trailer_url),
                    url=self.trailer_url if self.trailer_url else None,
                ),
                self._pill_btn(
                    "🎟️ Ingresso",
                    "#f59e0b",
                    color="#111111",
                    height=34,
                    on_click=lambda e: self._abrir_dialog_ingresso(),
                ),
                self._pill_btn(
                    f"🍿 Vi no cinema ({vezes_cinema}x)" if vezes_cinema else "🍿 Vi no cinema",
                    "#be123c",
                    height=34,
                    on_click=lambda e: self._abrir_form_sessao_cinema(filme, detalhes=detalhes, de_detalhe=True),
                ),
                self._pill_btn(
                    "📋 Indicar",
                    COR_CARD,
                    color=COR_DESTAQUE,
                    height=34,
                    on_click=self._copiar_indicacao,
                ),
            ],
        )

        poster_ctrl = self._poster_grande(
            self.poster_bytes_atual or (f"{POSTER_BASE}{filme['poster_path']}" if filme.get("poster_path") else None)
        )

        # Selos de nota, classificação e gêneros
        chips_nota_generos = [
            ft.Text(f"★ {filme.get('vote_average', 0):.1f}", size=22, weight=ft.FontWeight.BOLD, color="#f0c040"),
            ft.Text("/10", size=13, color=COR_TEXTO_FRACO),
        ]
        if cert_txt:
            chips_nota_generos.append(
                ft.Container(
                    bgcolor=cert_cor,
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                    content=ft.Text(cert_txt, color="white", size=11, weight=ft.FontWeight.BOLD),
                )
            )
        for g in generos[:5]:
            chips_nota_generos.append(
                ft.Container(
                    bgcolor="#1f2937",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                    content=ft.Text(g, color=COR_DESTAQUE, size=11, weight=ft.FontWeight.BOLD),
                )
            )

        # Elenco clicável
        creditos = detalhes.get("credits", {})
        elenco = [c for c in creditos.get("cast", [])[:5] if c.get("name")]
        diretor = next((c for c in creditos.get("crew", []) if c.get("job") == "Director"), None)
        elenco_controls = [self._pill_pessoa(c) for c in elenco] or [ft.Text("Não informado", color=COR_TEXTO_FRACO, size=13)]

        # Linha de Streaming e Coleção (com expand=True para quebrar linha no celular sem cortar)
        bloco_streaming = [
            ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.START,
                spacing=8,
                controls=[
                    ft.Text("Streaming:", color=COR_TEXTO_FRACO, size=13),
                    ft.Container(
                        expand=True,
                        on_click=(lambda e: self.page.run_task(self._abrir_url, self.streaming_url))
                        if self.streaming_url
                        else None,
                        content=ft.Text(
                            self.streaming_txt,
                            color="#4ade80" if self.streaming_url else COR_TEXTO_FRACO,
                            size=13,
                            weight=ft.FontWeight.BOLD,
                        ),
                    ),
                ],
            )
        ]
        no_meu = self._texto_no_meu_streaming(detalhes.get("watch/providers"))
        if no_meu:
            bloco_streaming.append(no_meu)
        if self.colecao_atual and self.colecao_atual.get("name"):
            bloco_streaming.append(
                ft.Row(
                    controls=[
                        self._pill_btn(
                            f"🎬 {self.colecao_atual['name']}",
                            "#1f2937",
                            color=COR_DESTAQUE,
                            height=30,
                            on_click=lambda e: self._abrir_colecao(),
                        )
                    ]
                )
            )

        # Sinopse
        sinopse = (detalhes.get("overview") or filme.get("overview") or "").strip() or "Sinopse não disponível."

        # Avaliação pessoal, etiquetas, citação e cofre de spoilers
        nota_p = fav_dados.get("nota_pessoal")
        comentario_p = fav_dados.get("comentario_pessoal", "")
        citacao_p = fav_dados.get("citacao_favorita", "")
        spoiler_p = fav_dados.get("nota_spoiler", "")
        etiquetas_p = fav_dados.get("etiquetas") or []

        txt_nota_p = (
            ft.Text(
                f"⭐ Sua Nota: {nota_p:.1f}/10",
                color=COR_NOTA_PESSOAL,
                weight=ft.FontWeight.BOLD,
                size=14,
                expand=True,
            )
            if nota_p is not None
            else ft.Text("⭐ Sem avaliação pessoal", color=COR_TEXTO_FRACO, size=13, expand=True)
        )

        controles_avaliacao = [
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    txt_nota_p,
                    self._pill_btn(
                        "✏️ Avaliar / Cofre",
                        COR_DESTAQUE,
                        color="white",
                        height=32,
                        on_click=lambda e: self._editar_nota_pessoal(),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.DELETE,
                        icon_color=COR_TEXTO_FRACO,
                        icon_size=18,
                        tooltip="Limpar avaliação pessoal",
                        visible=(
                            nota_p is not None
                            or bool(comentario_p)
                            or bool(citacao_p)
                            or bool(spoiler_p)
                            or bool(etiquetas_p)
                        ),
                        on_click=lambda e: self._limpar_nota_pessoal(),
                    ),
                ],
            )
        ]
        if etiquetas_p:
            controles_avaliacao.append(
                ft.Text(
                    "  ".join(f"🏷️ {t}" for t in etiquetas_p),
                    color="#c084fc",
                    size=12,
                    weight=ft.FontWeight.BOLD,
                )
            )
        if comentario_p:
            controles_avaliacao.append(
                ft.Text(f'💬 "{comentario_p}"', color=COR_TEXTO, size=13, italic=True)
            )
        if citacao_p:
            controles_avaliacao.append(
                ft.Container(
                    bgcolor="#111827",
                    border=ft.Border.all(1, "#f0c040"),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    content=ft.Text(
                        f'❝ "{citacao_p}"',
                        color="#f0c040",
                        size=12,
                        italic=True,
                        weight=ft.FontWeight.W_600,
                    ),
                )
            )
        if spoiler_p:
            estado_spoiler = {"aberto": False}
            lbl_sp_titulo = ft.Text(
                "🔒 Cofre de Spoiler (toque para revelar)",
                color=COR_FAVORITO,
                size=12,
                weight=ft.FontWeight.BOLD,
            )
            lbl_sp_texto = ft.Text(
                spoiler_p,
                color="white",
                size=12,
                visible=False,
                selectable=True,
            )

            def _toggle_spoiler(ev):
                estado_spoiler["aberto"] = not estado_spoiler["aberto"]
                lbl_sp_texto.visible = estado_spoiler["aberto"]
                lbl_sp_titulo.value = (
                    "🔓 Cofre de Spoiler (toque para ocultar)"
                    if estado_spoiler["aberto"]
                    else "🔒 Cofre de Spoiler (toque para revelar)"
                )
                lbl_sp_titulo.color = "#4ade80" if estado_spoiler["aberto"] else COR_FAVORITO
                try:
                    self.page.update()
                except Exception:
                    pass

            controles_avaliacao.append(
                ft.Container(
                    bgcolor="#1a1118",
                    border=ft.Border.all(1, COR_FAVORITO),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=7),
                    ink=True,
                    on_click=_toggle_spoiler,
                    content=ft.Column(
                        tight=True,
                        spacing=4,
                        controls=[lbl_sp_titulo, lbl_sp_texto],
                    ),
                )
            )

        if nota_p is not None or comentario_p:
            controles_avaliacao.append(
                ft.Row(
                    controls=[
                        self._pill_btn("📝 Card da Crítica", "#7c3aed", height=30, on_click=lambda e: self._gerar_card_critica())
                    ]
                )
            )
        card_avaliacao = _card(
            padding=12,
            content=ft.Column(spacing=6, controls=controles_avaliacao),
        )

        # Filmes similares
        if similares is None:
            similares = detalhes.get("similar", {}).get("results", [])[:6]
        similares_cards = [
            self._chip_relacionado(sim.get("title"), sim.get("vote_average"), lambda e, f=sim: self._carregar_detalhes(f))
            for sim in similares[:6]
        ]

        col_direita = ft.Column(
            spacing=8,
            controls=[
                ft.Text(filme.get("title", ""), size=20, weight=ft.FontWeight.BOLD, color="white"),
                ft.Text(filme.get("original_title", ""), size=12, color=COR_TEXTO_FRACO),
                ft.Row(wrap=True, spacing=6, run_spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=chips_nota_generos),
                ft.Row(
                    wrap=True,
                    spacing=12,
                    run_spacing=4,
                    controls=[
                        ft.Text(f"Ano: {ano}", color=COR_TEXTO, weight=ft.FontWeight.BOLD, size=13),
                        ft.Text(
                            f"Duração: {formatar_duracao(duracao)}",
                            color=COR_TEXTO,
                            weight=ft.FontWeight.BOLD,
                            size=13,
                        ),
                        *(
                            [ft.Text("  •  ".join(partes_fin), color=COR_TEXTO_FRACO, size=12)]
                            if partes_fin
                            else []
                        ),
                    ],
                ),
                ft.Row(
                    wrap=True,
                    spacing=6,
                    run_spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Text("Diretor:", color=COR_TEXTO_FRACO, size=13),
                        self._pill_pessoa(diretor or {"name": self.diretor_atual or "Desconhecido"}),
                    ],
                ),
                ft.Row(
                    wrap=True,
                    spacing=6,
                    run_spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[ft.Text("Elenco:", color=COR_TEXTO_FRACO, size=13), *elenco_controls],
                ),
                *bloco_streaming,
                ft.Text("Sinopse", color=COR_TEXTO_FRACO, weight=ft.FontWeight.BOLD, size=14),
                _card(
                    padding=12,
                    content=ft.Text(sinopse, color=COR_TEXTO, size=13, selectable=True),
                ),
                card_avaliacao,
                ft.Text(
                    f"Filmes Similares ({len(similares_cards)})"
                    if similares_cards
                    else "Filmes Similares (nenhum encontrado)",
                    color=COR_TEXTO_FRACO,
                    weight=ft.FontWeight.BOLD,
                    size=14,
                ),
                ft.Row(wrap=True, spacing=8, run_spacing=8, controls=similares_cards),
            ],
        )

        self.detalhe_scroll.controls = [
            barra_topo,
            ft.ResponsiveRow(
                spacing=20,
                run_spacing=16,
                controls=[
                    ft.Container(
                        col={"xs": 12, "md": 4},
                        alignment=ft.Alignment.TOP_CENTER,
                        content=poster_ctrl,
                    ),
                    ft.Container(
                        col={"xs": 12, "md": 8},
                        content=col_direita,
                    ),
                ],
            ),
        ]
        try:
            self.page.update()
        except Exception:
            pass

    def _toggle_favorito(self):
        if not self.filme_atual:
            return
        fid = self.filme_atual.get("id")
        titulo = self.filme_atual.get("title", "")
        if eh_favorito(fid):
            remover_favorito(fid)
            self._notificar(f"Removido dos favoritos: {titulo}", COR_BORDA)
        else:
            adicionar_favorito(self.filme_atual)
            self._notificar(f"Adicionado aos favoritos: {titulo}", COR_BOTAO)
        self._reconstruir_detalhe_ui()

    def _editar_nota_pessoal(self):
        if not self.filme_atual:
            return
        fid = self.filme_atual.get("id")
        nota_atual = obter_campo_favorito(fid, "nota_pessoal")
        comentario_atual = obter_campo_favorito(fid, "comentario_pessoal", "")
        citacao_atual = obter_campo_favorito(fid, "citacao_favorita", "")
        spoiler_atual = obter_campo_favorito(fid, "nota_spoiler", "")
        etiquetas_atuais = list(obter_campo_favorito(fid, "etiquetas") or [])

        campo_nota = ft.TextField(
            label="Sua nota (0 a 10)",
            value=str(nota_atual) if nota_atual is not None else "7.0",
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
        )
        campo_comentario = ft.TextField(
            label="💬 Comentário / Review sem spoiler (opcional)",
            value=comentario_atual,
            multiline=True,
            min_lines=2,
            max_lines=3,
            bgcolor=COR_BG,
            color="white",
        )
        campo_citacao = ft.TextField(
            label="❝ Citação / Frase Favorita do filme (opcional)",
            value=citacao_atual,
            bgcolor=COR_BG,
            color="white",
        )
        campo_spoiler = ft.TextField(
            label="🔒 Cofre de Spoilers / Teorias (fica oculto até tocar)",
            value=spoiler_atual,
            multiline=True,
            min_lines=2,
            max_lines=3,
            bgcolor=COR_BG,
            color="white",
        )
        campo_etiquetas = ft.TextField(
            label="🏷️ Etiquetas / Listas (separadas por vírgula)",
            value=", ".join(etiquetas_atuais),
            bgcolor=COR_BG,
            color="white",
        )
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        def _alternar_sugestao(tag):
            atuais = [t.strip() for t in (campo_etiquetas.value or "").split(",") if t.strip()]
            if tag in atuais:
                atuais.remove(tag)
            else:
                atuais.append(tag)
            campo_etiquetas.value = ", ".join(atuais)
            self.page.update()

        chips_sugestao = ft.Row(
            wrap=True,
            spacing=6,
            run_spacing=6,
            controls=[
                self._pill_btn(
                    f"+ {sug}",
                    COR_BG,
                    color=COR_DESTAQUE,
                    height=28,
                    on_click=lambda e, s=sug: _alternar_sugestao(s),
                )
                for sug in ("Ver com amigos", "Fim de semana", "Favoritos do ano", "Clássico", "Rever")
            ],
        )

        def _confirmar(e):
            nota_txt = (campo_nota.value or "").strip().replace(",", ".")
            comentario_txt = (campo_comentario.value or "").strip()
            citacao_txt = (campo_citacao.value or "").strip()
            spoiler_txt = (campo_spoiler.value or "").strip()
            etiquetas_lista = list(
                dict.fromkeys(t.strip() for t in (campo_etiquetas.value or "").split(",") if t.strip())
            )
            try:
                nota = float(nota_txt) if nota_txt else None
                if nota is not None and not (0 <= nota <= 10):
                    lbl_erro.value = "A nota deve estar entre 0 e 10!"
                    lbl_erro.visible = True
                    self.page.update()
                    return
                atualizar_favorito(
                    fid,
                    self.filme_atual,
                    nota_pessoal=nota,
                    comentario_pessoal=comentario_txt,
                    etiquetas=etiquetas_lista,
                    citacao_favorita=citacao_txt,
                    nota_spoiler=spoiler_txt,
                )
                for chave, val in (
                    ("nota_pessoal", nota),
                    ("comentario_pessoal", comentario_txt),
                    ("etiquetas", etiquetas_lista),
                    ("citacao_favorita", citacao_txt),
                    ("nota_spoiler", spoiler_txt),
                ):
                    if val not in (None, "", []):
                        self.filme_atual[chave] = val
                    else:
                        self.filme_atual.pop(chave, None)
                self.page.pop_dialog()
                self._reconstruir_detalhe_ui()
                self._notificar("Avaliação e Cofre salvos!", COR_BOTAO)
            except ValueError:
                lbl_erro.value = "Digite um número válido para a nota!"
                lbl_erro.visible = True
                self.page.update()

        self._abrir_dialogo(
            "⭐ Avaliação, Citação & Cofre",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    campo_nota,
                    campo_comentario,
                    campo_citacao,
                    campo_spoiler,
                    campo_etiquetas,
                    chips_sugestao,
                    lbl_erro,
                ],
            ),
            acoes=[
                self._pill_btn("Salvar", COR_BOTAO, color="white", height=36, on_click=_confirmar),
            ],
            fechar="Cancelar",
        )

    def _limpar_nota_pessoal(self):
        if not self.filme_atual:
            return
        fid = self.filme_atual.get("id")
        atualizar_favorito(
            fid,
            nota_pessoal=None,
            comentario_pessoal=None,
            etiquetas=None,
            citacao_favorita=None,
            nota_spoiler=None,
        )
        for chave in ("nota_pessoal", "comentario_pessoal", "etiquetas", "citacao_favorita", "nota_spoiler"):
            self.filme_atual.pop(chave, None)
        self._reconstruir_detalhe_ui()
        self._notificar("Avaliação pessoal removida.", COR_BORDA)

    async def _copiar_indicacao(self, e=None):
        if not self.filme_atual or not self.detalhes_atual:
            return
        filme, detalhes = self.filme_atual, self.detalhes_atual
        fid = filme.get("id")
        ano = (filme.get("release_date") or "")[:4]
        titulo = f"{filme.get('title', 'Filme')} ({ano})" if ano else filme.get("title", "Filme")
        nota_tmdb = f"{filme.get('vote_average', 0):.1f}".replace(".", ",")
        nota_p = obter_campo_favorito(fid, "nota_pessoal")
        comentario = obter_campo_favorito(fid, "comentario_pessoal", "")
        citacao = obter_campo_favorito(fid, "citacao_favorita", "")

        linhas = [f"🎬 *{titulo}* — ⭐ {nota_tmdb}/10"]
        if nota_p is not None:
            linhas[0] += f" (Minha nota: ⭐ {nota_p:.1f}/10)".replace(".", ",")

        generos = ", ".join(g["name"] for g in detalhes.get("genres", [])[:3])
        dur = formatar_duracao(detalhes.get("runtime")) if detalhes.get("runtime") else ""
        meta = " • ".join(p for p in (generos, f"⏱️ {dur}" if dur else "") if p)
        if meta:
            linhas.append(f"🎭 {meta}")
        if self.diretor_atual and self.diretor_atual != "Desconhecido":
            linhas.append(f"🎥 Direção: {self.diretor_atual}")
        if self.streaming_txt and "Indisponível" not in self.streaming_txt:
            linhas.append(f"Onde assistir: {self.streaming_txt}")
        if citacao:
            linhas.append(f'❝ *"{citacao}"*')
        if comentario:
            linhas.append(f'💬 "{comentario}"')
        if self.trailer_url:
            linhas.append(f"▶️ Trailer: {self.trailer_url}")

        texto = "\n".join(linhas)
        try:
            await self.clipboard.set(texto)
            self._notificar("📋 Indicação copiada! Só colar no WhatsApp.", COR_BOTAO)
        except Exception:
            try:
                await self.share.share_text(texto, title=titulo)
            except Exception:
                pass

    # --- Ingresso 1080x1920 e Card Status 1080x1920 ---

    def _abrir_dialog_ingresso(self):
        if not self.filme_atual or not self.detalhes_atual:
            return
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar a imagem.", COR_FAVORITO)
            return

        filme, detalhes = self.filme_atual, self.detalhes_atual
        agora = datetime.now()

        c_data = ft.TextField(
            label="Data (dd/mm/aaaa)",
            value=agora.strftime("%d/%m/%Y"),
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        c_hora = ft.TextField(
            label="Horário (hh:mm)",
            value=agora.strftime("%H:%M"),
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        c_cinema = ft.TextField(label="Cinema (opcional)", value="", bgcolor=COR_BG, color="white", dense=True)
        c_sala = ft.TextField(
            label="Sala (opcional)",
            value="",
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        c_assento = ft.TextField(
            label="Assento (opcional)",
            value="",
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        chk_assistido = ft.Checkbox(label="Marcar como assistido em Meus Filmes", value=True)
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        def _confirmar(e):
            valores = {
                "data": (c_data.value or "").strip(),
                "hora": (c_hora.value or "").strip(),
                "cinema": (c_cinema.value or "").strip(),
                "sala": (c_sala.value or "").strip(),
                "assento": (c_assento.value or "").strip(),
            }
            try:
                quando = datetime.strptime(f"{valores['data']} {valores['hora']}", "%d/%m/%Y %H:%M")
            except ValueError:
                lbl_erro.value = "Data ou horário inválido! Use dd/mm/aaaa e hh:mm."
                lbl_erro.visible = True
                self.page.update()
                return

            self.page.pop_dialog()
            self._processar_ingresso(filme, detalhes, quando, valores, bool(chk_assistido.value))

        self._abrir_dialogo(
            ft.Text("🎟️ Ingresso para o Status", weight=ft.FontWeight.BOLD, color="white", size=17),
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Text(
                        filme.get("title", ""),
                        color=COR_DESTAQUE,
                        weight=ft.FontWeight.BOLD,
                        size=14,
                        max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Row(spacing=8, controls=[c_data, c_hora]),
                    c_cinema,
                    ft.Row(spacing=8, controls=[c_sala, c_assento]),
                    chk_assistido,
                    lbl_erro,
                ],
            ),
            acoes=[
                self._pill_btn(
                    "🎟️ Gerar Ingresso",
                    "#f59e0b",
                    color="#111111",
                    height=36,
                    on_click=_confirmar,
                ),
            ],
            fechar="Cancelar",
        )

    def _processar_ingresso(self, filme, detalhes, quando, valores, marcar_assistido):
        fid = filme.get("id")
        sala_assento = []
        if valores["sala"]:
            sala_assento.append(
                valores["sala"] if valores["sala"].lower().startswith("sala") else f"Sala {valores['sala']}"
            )
        if valores["assento"]:
            sala_assento.append(valores["assento"])

        generos = [g["name"] for g in detalhes.get("genres", [])][:3]
        meta = " • ".join(
            p
            for p in (
                (filme.get("release_date") or "")[:4],
                formatar_duracao(detalhes.get("runtime")) if detalhes.get("runtime") else "",
                ", ".join(generos),
            )
            if p
        )
        nota = obter_campo_favorito(fid, "nota_pessoal")
        info = {
            "titulo": filme.get("title", ""),
            "meta": meta,
            "sinopse": detalhes.get("overview") or filme.get("overview", ""),
            "diretor": self.diretor_atual or "Desconhecido",
            "estreia": extrair_estreia_br(detalhes),
            "data": f"{DIAS_SEMANA[quando.weekday()]}, {quando:%d/%m/%Y}",
            "hora": quando.strftime("%H:%M"),
            "cinema": valores["cinema"],
            "sala": " • ".join(sala_assento),
            "nota": f"{nota:.1f}/10".replace(".", ",") if nota is not None else "",
            "numero": f"{(int(fid or 0) * 7919 + int(quando.strftime('%j%H%M'))) % 1000000:06d}",
        }

        if marcar_assistido:
            atualizar_favorito(
                fid,
                filme,
                assistido=True,
                assistido_em=quando.strftime("%Y-%m-%d %H:%M"),
                duracao=detalhes.get("runtime"),
            )
            self._reconstruir_detalhe_ui()

        slug = re.sub(r"[^\w\-]+", "_", filme.get("title", "filme")).strip("_")[:40] or "filme"
        nome_arquivo = f"ingresso_{slug}_{quando:%Y%m%d}.png"
        poster_path = filme.get("poster_path")
        poster_baixo = self.poster_bytes_atual
        self._set_status("🎟️ Gerando seu ingresso...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                dados = baixar_imagem(poster_path, POSTER_HD) or poster_baixo
                img = gerar_ingresso_png(info, dados)
                png_bytes = imagem_png(img)
                self._set_status("🎟️ Ingresso gerado!", COR_BOTAO)
                self._exibir_preview_imagem(
                    titulo="🎟️ Seu Ingresso está Pronto!",
                    img_pil=img,
                    png_bytes=png_bytes,
                    nome_arquivo=nome_arquivo,
                )
            except Exception as e:
                self._tratar_erro(e, "Não foi possível gerar o ingresso.")

        self.page.run_thread(_exec)

    def _exibir_preview_imagem(self, titulo: str, img_pil, png_bytes: bytes, nome_arquivo: str):
        async def _compartilhar(e):
            try:
                await self.share.share_files(
                    [ft.ShareFile(data=png_bytes, mime_type="image/png", name=nome_arquivo)],
                    text=titulo,
                )
            except Exception as ex:
                self._notificar(f"Não foi possível compartilhar: {ex}", COR_FAVORITO)

        async def _copiar(e):
            try:
                if sys.platform == "win32":
                    await asyncio.to_thread(copiar_imagem_clipboard_windows, img_pil)
                else:
                    await self.clipboard.set_image(png_bytes)
                self._notificar("📋 Imagem copiada para a área de transferência!", COR_BOTAO)
            except Exception:
                await _compartilhar(e)

        async def _salvar(e):
            # No celular o próprio seletor grava o arquivo; aqui só no app de computador
            mobile = self.page.platform.is_mobile()
            try:
                caminho = await self.file_picker.save_file(
                    dialog_title="Salvar imagem PNG",
                    file_name=nome_arquivo,
                    allowed_extensions=["png"],
                    src_bytes=png_bytes,
                )
                if caminho:
                    # No Android/iOS o seletor nativo já grava os bytes (o caminho pode ser um content://)
                    if not mobile and not Path(caminho).exists():
                        Path(caminho).write_bytes(png_bytes)
                    self._notificar(f"💾 Salvo em {Path(caminho).name}", COR_BOTAO)
            except Exception:
                if mobile:
                    # A pasta interna do app não é acessível ao usuário no celular: oferece o compartilhamento
                    await _compartilhar(e)
                    return
                pasta = APP_DIR / nome_arquivo
                pasta.write_bytes(png_bytes)
                self._notificar(f"💾 Salvo em {pasta}", COR_BOTAO)

        self._abrir_dialogo(
            titulo,
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                controls=[
                    ft.Image(
                        src=png_bytes,
                        width=195,
                        height=346,
                        fit=ft.BoxFit.CONTAIN,
                        border_radius=12,
                    ),
                    ft.Row(
                        wrap=True,
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=6,
                        run_spacing=6,
                        controls=[
                            self._pill_btn(
                                "📤 Status / Stories",
                                COR_BOTAO,
                                color="white",
                                height=34,
                                on_click=_compartilhar,
                            ),
                            self._pill_btn(
                                "📋 Copiar",
                                COR_DESTAQUE,
                                color="white",
                                height=34,
                                on_click=_copiar,
                            ),
                            self._pill_btn(
                                "💾 Salvar PNG",
                                "#f59e0b",
                                color="#111111",
                                height=34,
                                on_click=_salvar,
                            ),
                        ],
                    ),
                ],
            ),
        )

    # --- Meus Filmes (Favoritos), Card Status, Match Amigo, Estatísticas e Exportação ---

    def _abrir_ferramentas(self):
        """Painel que sobe da parte de baixo com todas as ferramentas de Meus Filmes, por categoria."""
        grupos = [
            ("🍿 O que assistir", [
                ("📺", "Assistir Agora", self._abrir_assistir_agora),
                ("🎲", "Sorteio", self._filme_aleatorio),
                ("🍿", "Noite Temática", self._abrir_noite_tematica),
                ("⏱️", "Maratona", self._abrir_planejador_maratona),
                ("⚔️", "Mata-Mata", self._abrir_mata_mata),
                ("🤝", "Match Amigo", self._comparar_com_amigo),
            ]),
            ("📸 Cards para o Status", [
                ("👑", "Tier List", self._abrir_tierlist_card),
                ("🃏", "Batalha 1x1", self._abrir_batalha_card),
                ("🏆", "Wrapped", self._gerar_card_wrapped),
                ("📸", "Card Status", self._abrir_card_status),
            ]),
            ("🎮 Jogos", [
                ("🎮", "Quiz", self._abrir_quiz),
                ("🎰", "Bingo", self._abrir_bingo_cinefilo),
                ("🎭", "Conexão 2x", self._abrir_conexao_dupla),
                ("🎂", "Ano / Época", self._abrir_maquina_do_tempo),
            ]),
            ("📊 Sua jornada", [
                ("📊", "Estatísticas", self._mostrar_estatisticas),
                ("🎦", "Cinema do Ano", self._abrir_cinema_do_ano),
                ("📅", "Diário", self._abrir_diario),
                ("🌍", "Passaporte", self._abrir_passaporte),
                ("🏅", "Conquistas", self._abrir_conquistas),
                ("🎯", "Meta Anual", self._abrir_meta_anual),
                ("💰", "Economia", self._abrir_calculadora_economia),
            ]),
            ("🔧 Seus dados", [
                ("📚", "Minhas Listas", self._abrir_minhas_listas),
                ("📡", "Meus Streamings", self._abrir_meus_streamings),
                ("🔔", "Lembretes", self._abrir_lembretes),
                ("💾", "Backup", self._abrir_dialog_exportar),
            ]),
        ]

        def _ao_tocar(acao):
            async def _handler(e):
                self.page.pop_dialog()
                resultado = acao()
                if asyncio.iscoroutine(resultado):
                    await resultado
            return _handler

        controles = []
        for titulo, itens in grupos:
            controles.append(ft.Text(titulo, color=COR_TEXTO, size=13, weight=ft.FontWeight.BOLD))
            controles.append(
                ft.Row(
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                    controls=[
                        ft.Container(
                            width=74,
                            height=70,
                            bgcolor=COR_BG,
                            border_radius=12,
                            ink=True,
                            on_click=_ao_tocar(acao),
                            alignment=ft.Alignment.CENTER,
                            content=ft.Column(
                                spacing=2,
                                tight=True,
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Text(emoji, size=22),
                                    ft.Text(nome, size=10, color=COR_TEXTO, text_align=ft.TextAlign.CENTER, max_lines=2),
                                ],
                            ),
                        )
                        for emoji, nome, acao in itens
                    ],
                )
            )
        self.page.show_dialog(
            ft.BottomSheet(
                scrollable=True,
                content=ft.Container(
                    padding=ft.Padding.only(left=16, right=16, top=6, bottom=20),
                    content=ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, spacing=8, controls=controles),
                ),
            )
        )

    def _show_favoritos(self):
        self._atualizar_lista_favoritos()
        self._show_view("favoritos")

    def _definir_filtro_favoritos(self, status: str):
        self.filtro_fav_status = status
        for chave, btn in self.btns_filtro_fav.items():
            ativo = (chave == status)
            btn.bgcolor = COR_DESTAQUE if ativo else COR_BORDA
            btn.color = "white" if ativo else COR_TEXTO
            if isinstance(btn.content, ft.Text):
                btn.content.color = "white" if ativo else COR_TEXTO
        self._atualizar_lista_favoritos()

    def _on_toggle_assistido(self, filme_id):
        alternar_assistido(filme_id)
        self._atualizar_lista_favoritos()

    def _atualizar_lista_favoritos(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self.lbl_favoritos_titulo.value = "Meus Filmes"
            self.favoritos_items.controls = [
                ft.Container(
                    padding=40,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        "Nenhum filme favoritado ainda.\n\nBusque um filme e toque em '♡ Favoritar' para adicioná-lo aqui.",
                        color=COR_TEXTO_FRACO,
                        size=14,
                        text_align=ft.TextAlign.CENTER,
                    ),
                )
            ]
            try:
                self.page.update()
            except Exception:
                pass
            return

        assistidos = sum(1 for f in favoritos if f.get("assistido", False))
        self.lbl_favoritos_titulo.value = f"Meus Filmes ({assistidos}/{len(favoritos)})"

        opcoes_tags = ["Todas"] + obter_todas_etiquetas()
        self.etiqueta_fav_dropdown.options = [ft.DropdownOption(key=t, text=t) for t in opcoes_tags]
        tag_sel = self.etiqueta_fav_dropdown.value or "Todas"
        if tag_sel not in opcoes_tags:
            tag_sel = "Todas"
            self.etiqueta_fav_dropdown.value = "Todas"

        if self.filtro_fav_status == "assistidos":
            favoritos = [f for f in favoritos if f.get("assistido", False)]
        elif self.filtro_fav_status == "nao_assistidos":
            favoritos = [f for f in favoritos if not f.get("assistido", False)]

        if tag_sel and tag_sel != "Todas":
            favoritos = [f for f in favoritos if tag_sel in (f.get("etiquetas") or [])]

        termo = (self.entry_busca_fav.value or "").strip().lower()
        if termo:
            favoritos = [
                f
                for f in favoritos
                if termo in f.get("title", "").lower()
                or termo in f.get("original_title", "").lower()
                or termo in f.get("comentario_pessoal", "").lower()
                or any(termo in t.lower() for t in (f.get("etiquetas") or []))
            ]

        if not favoritos:
            self.favoritos_items.controls = [
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        "Nenhum filme corresponde ao filtro selecionado.",
                        color=COR_TEXTO_FRACO,
                        size=14,
                    ),
                )
            ]
            self.page.update()
            return

        criterio = self._ordenacao_map.get(self.ordenacao_dropdown.value or "Data de adição", "data_adicao")
        ordenados = ordenar_favoritos(favoritos, criterio)
        controles_fav = []
        banner_meta = self._construir_banner_meta_anual()
        if banner_meta is not None:
            controles_fav.append(banner_meta)
        controles_fav.extend(
            self._criar_card_filme(f, i, de_favoritos=True) for i, f in enumerate(ordenados, 1)
        )
        self.favoritos_items.controls = controles_fav
        try:
            self.page.update()
        except Exception:
            pass

    def _calcular_dados_meta_anual(self):
        cfg = carregar_config_app()
        meta = int(cfg.get("meta_anual", 30))
        ano_atual = str(datetime.now().year)
        todos_fav = carregar_favoritos()
        assistidos_todos = [f for f in todos_fav if f.get("assistido", False)]
        assistidos_ano = [
            f
            for f in assistidos_todos
            if (f.get("assistido_em") or "").startswith(ano_atual)
            or (not f.get("assistido_em") and (f.get("adicionado_em") or "").startswith(ano_atual))
        ]
        # Se nenhum filme tinha data do ano atual registrada, usa o total de assistidos
        qtd_vistos = len(assistidos_ano) if assistidos_ano else len(assistidos_todos)
        dia_do_ano = max(1, datetime.now().timetuple().tm_yday)
        esperado_hoje = (meta * dia_do_ano) / 365.0 if meta > 0 else 0
        diff = qtd_vistos - esperado_hoje
        return meta, qtd_vistos, esperado_hoje, diff, int(ano_atual)

    def _construir_banner_meta_anual(self):
        meta, qtd_vistos, esperado_hoje, diff, ano_atual = self._calcular_dados_meta_anual()
        if meta <= 0:
            return None
        pct = min(100.0, (qtd_vistos / meta) * 100)
        if qtd_vistos >= meta:
            ritmo_txt = "🏆 Meta anual concluída!"
            cor_r = "#f0c040"
        elif diff >= 0.8:
            ritmo_txt = f"🔥 Adiantado (+{diff:.0f} filme(s) no ritmo)"
            cor_r = "#4ade80"
        elif diff >= -0.8:
            ritmo_txt = "✅ No ritmo ideal do ano"
            cor_r = COR_DESTAQUE
        else:
            ritmo_txt = f"⚡ {abs(diff):.0f} filme(s) atrás do ritmo"
            cor_r = "#f59e0b"

        return ft.Container(
            bgcolor="#111827",
            border=ft.Border.all(1, COR_BORDA),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            ink=True,
            on_click=lambda e: self._abrir_meta_anual(),
            content=ft.Column(
                tight=True,
                spacing=4,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(
                                f"🎯 Meta {ano_atual}: {qtd_vistos}/{meta} filmes ({pct:.0f}%)",
                                color="white",
                                weight=ft.FontWeight.BOLD,
                                size=12,
                                expand=True,
                            ),
                            ft.Text(ritmo_txt, color=cor_r, weight=ft.FontWeight.BOLD, size=11),
                        ],
                    ),
                    ft.ProgressBar(
                        value=min(1.0, qtd_vistos / max(meta, 1)),
                        color=cor_r,
                        bgcolor=COR_BG,
                        bar_height=6,
                    ),
                ],
            ),
        )

    def _abrir_meta_anual(self):
        meta, qtd_vistos, esperado_hoje, diff, ano_atual = self._calcular_dados_meta_anual()
        c_meta = ft.TextField(
            label=f"Sua meta de filmes para {ano_atual}",
            value=str(meta if meta > 0 else 30),
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            dense=True,
        )
        lbl_err = ft.Text("", color=COR_FAVORITO, size=11, visible=False)

        def _definir_rapido(val):
            c_meta.value = str(val)
            self.page.update()

        def _salvar_meta(ev):
            txt = (c_meta.value or "").strip()
            try:
                novo_val = int(txt)
                if not (0 <= novo_val <= 1000):
                    raise ValueError
            except ValueError:
                lbl_err.value = "Digite um número entre 1 e 1000 (ou 0 para ocultar)."
                lbl_err.visible = True
                self.page.update()
                return
            cfg = carregar_config_app()
            cfg["meta_anual"] = novo_val
            salvar_config_app(cfg)
            self.page.pop_dialog()
            self._atualizar_lista_favoritos()
            self._notificar(f"🎯 Meta anual de {ano_atual} atualizada para {novo_val} filmes!", COR_BOTAO)

        faltam = max(0, meta - qtd_vistos) if meta > 0 else 0
        meses_restantes = max(1, 12 - datetime.now().month + 1)
        por_mes = faltam / meses_restantes

        self._abrir_dialogo(
            f"🎯 Desafio Cinéfilo {ano_atual}",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Text(
                        f"Você já assistiu a {qtd_vistos} filme(s) • Ideal até hoje: {esperado_hoje:.0f} filme(s)",
                        color=COR_DESTAQUE,
                        weight=ft.FontWeight.BOLD,
                        size=12,
                    ),
                    ft.Text(
                        f"Faltam {faltam} filme(s) (~{por_mes:.1f} por mês até dezembro)."
                        if faltam > 0
                        else "🎉 Parabéns! Você já bateu sua meta do ano!",
                        color="#4ade80" if faltam == 0 else COR_TEXTO_FRACO,
                        size=12,
                    ),
                    c_meta,
                    ft.Row(
                        wrap=True,
                        spacing=6,
                        run_spacing=6,
                        controls=[
                            self._pill_btn(
                                f"🎯 {n} filmes",
                                COR_BORDA,
                                color="white",
                                height=28,
                                on_click=lambda e, v=n: _definir_rapido(v),
                            )
                            for n in (12, 24, 36, 50, 75, 100)
                        ],
                    ),
                    lbl_err,
                ],
            ),
            acoes=[
                self._pill_btn("Salvar Meta", COR_BOTAO, color="white", height=34, on_click=_salvar_meta),
            ],
            fechar="Cancelar",
        )

    # --- Cinema do Ano: idas ao cinema (o mesmo filme pode ser registrado mais de uma vez) ---

    def _abrir_cinema_do_ano(self, ano=None):
        sessoes = carregar_sessoes_cinema()
        ano = ano or date.today().year
        r = resumo_cinema(ano, sessoes)

        def _trocar_ano(novo):
            self.page.pop_dialog()
            self._abrir_cinema_do_ano(novo)

        def _adicionar(e):
            self.page.pop_dialog()
            self._abrir_busca_cinema(ano)

        def _titulo_secao(texto):
            return ft.Text(texto, color="white", weight=ft.FontWeight.BOLD, size=14)

        controles = []
        anos = anos_com_sessoes(sessoes)
        if len(anos) > 1:
            controles.append(
                ft.Row(
                    scroll=ft.ScrollMode.AUTO,
                    spacing=6,
                    controls=[
                        self._pill_btn(
                            str(a),
                            COR_DESTAQUE if a == ano else COR_BORDA,
                            color="white" if a == ano else COR_TEXTO,
                            height=28,
                            on_click=lambda e, a=a: _trocar_ano(a),
                        )
                        for a in anos
                    ],
                )
            )

        if not r["total"]:
            controles.append(
                ft.Text(
                    f"Nenhuma ida ao cinema registrada em {ano}.\n\n"
                    "Toque em ➕ Adicionar e coloque cada filme que você viu na sala. "
                    "Foi duas vezes ver o mesmo filme? É só adicionar de novo: cada ida conta. "
                    "Não lembra a data? Tudo bem, ela é opcional.",
                    color=COR_TEXTO_FRACO,
                    size=12,
                )
            )
        else:
            horas, mins = divmod(r["minutos"], 60)
            metricas = [
                (str(r["total"]), "Idas ao cinema", COR_ASSISTIDO),
                (str(r["filmes"]), "Filmes diferentes", COR_DESTAQUE),
                (f"{horas}h {mins:02d}m", "Horas na sala", "#a855f7"),
                (str(sum(v - 1 for _, v in r["reprises"])), "Reprises", COR_NOTA_PESSOAL),
                (str(r["lancamentos"]), f"Lançamentos {ano}", "#06b6d4"),
            ]
            if r["qtd_precos"]:
                metricas.append((formatar_reais(r["gasto"]), "Gasto", COR_FAVORITO))
                metricas.append((formatar_reais(r["gasto"] / r["qtd_precos"]), "Média do ingresso", COR_FAVORITO))
            controles.append(
                ft.Row(
                    wrap=True,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=8,
                    run_spacing=8,
                    controls=[self._card_metrica(v, rotulo, cor) for v, rotulo, cor in metricas],
                )
            )
            if r["sem_duracao"]:
                controles.append(
                    ft.Text(
                        f"⏱️ {r['sem_duracao']} sessão(ões) sem duração no TMDB: contei {DURACAO_FILME_PADRAO} min cada.",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    )
                )

            destaques = [f"🔁 {f.get('title', '')}: {vezes}x no cinema" for f, vezes in r["reprises"][:3]]
            if r["generos"]:
                destaques.append(f"🎭 Gênero do ano: {r['generos'][0][0]} ({r['generos'][0][1]}x)")
            if any(r["meses"]):
                mes_top = max(range(12), key=lambda i: r["meses"][i])
                destaques.append(f"📅 Mês mais movimentado: {MESES_NOMES[mes_top]} ({r['meses'][mes_top]} sessão(ões))")
            if any(r["dias_semana"]):
                dia_top = max(range(7), key=lambda i: r["dias_semana"][i])
                destaques.append(f"📆 Dia favorito: {DIAS_SEMANA_NOMES[dia_top]} ({r['dias_semana'][dia_top]}x)")
            if r["cinemas"]:
                destaques.append(f"🏢 Cinema favorito: {r['cinemas'][0][0]} ({r['cinemas'][0][1]}x)")
            if r["mais_longo"]:
                destaques.append(
                    f"⏳ Mais longo: {r['mais_longo'].get('title', '')} ({formatar_duracao(r['mais_longo']['duracao'])})"
                )
            if r["melhor_nota"]:
                filme_n, nota_n = r["melhor_nota"]
                destaques.append(f"⭐ Sua maior nota: {filme_n.get('title', '')} ({nota_n:.1f})")
            primeiro, ultimo = r["primeiro"], r["ultimo"]
            if primeiro:
                destaques.append(f"🎬 Primeiro do ano: {primeiro.get('title', '')} ({formatar_data_sessao(primeiro.get('data'))})")
            if ultimo and ultimo is not primeiro:
                destaques.append(f"🎬 Mais recente: {ultimo.get('title', '')} ({formatar_data_sessao(ultimo.get('data'))})")
            controles.append(_titulo_secao("✨ Destaques"))
            controles.extend(ft.Text(t, color=COR_TEXTO, size=12) for t in destaques)

            if any(r["meses"]):
                controles.append(_titulo_secao("📅 Mês a mês"))
                controles.append(self._grafico_meses_cinema(r["meses"]))
                if r["sem_mes"]:
                    controles.append(
                        ft.Text(f"+ {r['sem_mes']} sessão(ões) sem data (contam em todo o resto).", color=COR_TEXTO_FRACO, size=11)
                    )

            if r["generos"]:
                controles.append(_titulo_secao("🎭 Gêneros (cada ida conta)"))
                maior = r["generos"][0][1]
                cores = ["#e11d48", "#a855f7", "#f0c040", "#58a6ff", "#238636", "#06b6d4", "#ec4899", "#14b8a6"]
                for idx, (gen, qtd) in enumerate(r["generos"][:8]):
                    controles.append(
                        ft.Column(
                            spacing=2,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(gen, color=COR_TEXTO, size=12, weight=ft.FontWeight.BOLD),
                                        ft.Text(f"{qtd}x ({qtd / r['total'] * 100:.0f}% das idas)", color=COR_TEXTO_FRACO, size=12),
                                    ],
                                ),
                                ft.ProgressBar(value=qtd / maior, color=cores[idx % len(cores)], bgcolor=COR_BG, bar_height=8),
                            ],
                        )
                    )

            controles.append(_titulo_secao("🎟️ Suas sessões (toque para editar)"))
            controles.extend(self._linhas_sessoes_cinema(r["sessoes"], ano))

        acoes = [self._pill_btn("➕ Adicionar", COR_BOTAO, height=34, on_click=_adicionar)]
        if r["total"]:
            acoes.insert(0, self._pill_btn("📸 Card", "#e11d48", height=34, on_click=lambda e: self._gerar_card_cinema(r)))
        self._abrir_dialogo(
            f"🎦 Meu {ano} no Cinema",
            ft.Container(height=420, content=ft.ListView(spacing=8, controls=controles)),
            acoes=acoes,
        )

    @staticmethod
    def _grafico_meses_cinema(meses):
        maior = max(meses) or 1
        return ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.END,
            spacing=2,
            controls=[
                ft.Column(
                    spacing=2,
                    tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Text(str(qtd) if qtd else "", size=9, color=COR_TEXTO_FRACO),
                        ft.Container(
                            width=14,
                            height=max(3, int(60 * qtd / maior)),
                            border_radius=3,
                            bgcolor=("#e11d48" if qtd == maior else COR_DESTAQUE) if qtd else COR_BORDA,
                        ),
                        ft.Text(MESES_NOMES[i][:3], size=9, color=COR_TEXTO_FRACO),
                    ],
                )
                for i, qtd in enumerate(meses)
            ],
        )

    def _linhas_sessoes_cinema(self, sessoes, ano):
        """Sessões do ano, da mais recente para a mais antiga, separadas por mês e com a marca de 2ª, 3ª vez..."""
        vez, ordinal = Counter(), {}
        for s in sessoes:
            vez[s.get("id")] += 1
            ordinal[s.get("sessao_id")] = vez[s.get("id")]

        def _editar(s):
            self.page.pop_dialog()
            self._abrir_form_sessao_cinema(s, ano=ano, sessao=s)

        linhas, mes_atual = [], 0
        for s in reversed(sessoes):  # as sem data vêm por último
            ano_s, mes, dia = partes_data_sessao(s["data"])
            if mes != mes_atual:
                mes_atual = mes
                grupo = MESES_NOMES[mes - 1] if mes else "Sem data"
                linhas.append(ft.Text(f"🗓️ {grupo}", color=COR_DESTAQUE, size=12, weight=ft.FontWeight.BOLD))
            if dia:
                info = [f"{dia:02d}/{mes:02d} ({DIAS_SEMANA[date(ano_s, mes, dia).weekday()].lower()})"]
            else:
                info = ["dia não lembrado" if mes else "data não lembrada"]
            if s.get("cinema"):
                info.append(s["cinema"])
            if s.get("preco") is not None:
                info.append(formatar_reais(s["preco"]))
            n = ordinal.get(s.get("sessao_id"), 1)
            linhas.append(
                ft.Container(
                    bgcolor=COR_BG,
                    border=ft.Border.all(1, COR_BORDA),
                    border_radius=8,
                    padding=8,
                    ink=True,
                    on_click=lambda e, s=s: _editar(s),
                    content=ft.Row(
                        spacing=10,
                        controls=[
                            self._miniatura(s.get("poster_path")),
                            ft.Column(
                                expand=True,
                                spacing=2,
                                tight=True,
                                controls=[
                                    ft.Text(
                                        s.get("title", ""),
                                        color="white",
                                        weight=ft.FontWeight.BOLD,
                                        size=13,
                                        max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text("  •  ".join(info), color=COR_TEXTO_FRACO, size=11),
                                    *(
                                        [ft.Text(f"🔁 {n}ª vez no cinema", color=COR_NOTA_PESSOAL, size=11, weight=ft.FontWeight.BOLD)]
                                        if n > 1
                                        else []
                                    ),
                                ],
                            ),
                        ],
                    ),
                )
            )
        return linhas

    def _abrir_busca_cinema(self, ano, aviso=""):
        """Busca no TMDB o filme visto no cinema. Depois de salvar, volta aqui para adicionar o próximo."""
        contagem = Counter(s.get("id") for s in carregar_sessoes_cinema())
        campo = ft.TextField(
            hint_text="Nome do filme...",
            autofocus=True,
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        resultados = ft.ListView(spacing=6)
        lbl = ft.Text(
            aviso or "Busque cada filme que você viu no cinema. Viu duas vezes? Adicione duas vezes.",
            color="#4ade80" if aviso else COR_TEXTO_FRACO,
            size=12,
        )

        def _escolher(filme):
            self.page.pop_dialog()
            self._abrir_form_sessao_cinema(filme, ano=ano)

        def _linha(filme):
            ano_l = (filme.get("release_date") or "")[:4] or "—"
            vezes = contagem.get(filme.get("id"), 0)
            textos_linha = [
                ft.Text(
                    f"{filme.get('title', '')} ({ano_l})",
                    color="white",
                    size=13,
                    weight=ft.FontWeight.BOLD,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                )
            ]
            if filme.get("original_title") and filme.get("original_title") != filme.get("title"):
                textos_linha.append(ft.Text(filme["original_title"], color=COR_TEXTO_FRACO, size=11, max_lines=1))
            if vezes:
                textos_linha.append(ft.Text(f"🎟️ Já registrado {vezes}x", color=COR_NOTA_PESSOAL, size=11, weight=ft.FontWeight.BOLD))
            return ft.Container(
                bgcolor=COR_BG,
                border=ft.Border.all(1, COR_BORDA),
                border_radius=8,
                padding=6,
                ink=True,
                on_click=lambda e: _escolher(filme),
                content=ft.Row(
                    spacing=10,
                    controls=[
                        self._miniatura(filme.get("poster_path")),
                        ft.Column(expand=True, spacing=2, tight=True, controls=textos_linha),
                    ],
                ),
            )

        def _buscar(e=None):
            consulta = (campo.value or "").strip()
            if not consulta:
                return
            lbl.value, lbl.color = "🔎 Buscando...", COR_TEXTO_FRACO
            self.page.update()

            def _exec():
                try:
                    achados = _api_get("/search/movie", {"query": consulta}).get("results", [])[:15]
                except Exception:
                    lbl.value, lbl.color = "Não foi possível buscar. Confira a internet e a chave da API.", COR_FAVORITO
                    self.page.update()
                    return
                resultados.controls = [_linha(f) for f in achados]
                lbl.value = f"{len(achados)} resultado(s). Toque no filme certo:" if achados else "Nenhum filme encontrado."
                lbl.color = COR_TEXTO_FRACO
                self.page.update()

            self.page.run_thread(_exec)

        def _ver_resumo(e):
            self.page.pop_dialog()
            self._abrir_cinema_do_ano(ano)

        campo.on_submit = _buscar
        self._abrir_dialogo(
            "➕ Adicionar ida ao cinema",
            ft.Column(
                tight=True,
                spacing=8,
                controls=[
                    ft.Row(
                        spacing=6,
                        controls=[
                            campo,
                            ft.IconButton(icon=ft.Icons.SEARCH, bgcolor=COR_BOTAO, icon_color="white", on_click=_buscar),
                        ],
                    ),
                    lbl,
                    ft.Container(height=320, content=resultados),
                ],
            ),
            acoes=[self._pill_btn("📊 Ver estatísticas", COR_DESTAQUE, height=34, on_click=_ver_resumo)],
        )
        return campo, resultados

    def _abrir_form_sessao_cinema(self, filme, ano=None, sessao=None, detalhes=None, de_detalhe=False):
        """Adiciona uma ida ao cinema (sessao=None) ou edita/remove uma já registrada."""
        hoje = date.today()
        ano = ano or hoje.year
        sessoes = carregar_sessoes_cinema()
        vezes = sum(1 for s in sessoes if s.get("id") == filme.get("id"))
        if sessao:
            ano_ini, mes_ini, dia_ini = partes_data_sessao(sessao["data"])
            cinema_ini = sessao.get("cinema", "")
            preco_ini = sessao.get("preco")
        else:
            ano_ini, mes_ini, dia_ini = ano, None, None  # a data é opcional: muita gente não lembra
            recentes = sorted(sessoes, key=lambda s: s.get("registrado_em", ""), reverse=True)
            cinema_ini = next((s["cinema"] for s in recentes if s.get("cinema")), "")
            preco_ini = None

        c_dia = ft.TextField(
            label="Dia",
            value=str(dia_ini or ""),
            width=70,
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            dense=True,
        )
        dd_mes = ft.Dropdown(
            label="Mês",
            value=str(mes_ini or 0),
            width=150,
            text_size=13,
            dense=True,
            options=[ft.DropdownOption(key="0", text="Não lembro")]
            + [ft.DropdownOption(key=str(i + 1), text=nome) for i, nome in enumerate(MESES_NOMES)],
        )
        dd_ano = ft.Dropdown(
            label="Ano",
            value=str(ano_ini),
            width=100,
            text_size=13,
            dense=True,
            options=[
                ft.DropdownOption(key=str(a), text=str(a))
                for a in sorted({*range(hoje.year - 5, hoje.year + 1), ano_ini}, reverse=True)
            ],
        )

        def _usar_hoje(e):
            c_dia.value, dd_mes.value, dd_ano.value = str(hoje.day), str(hoje.month), str(hoje.year)
            self.page.update()

        linha_data = ft.Row(wrap=True, spacing=6, run_spacing=6, controls=[c_dia, dd_mes, dd_ano])
        ajuda_data = ft.Row(
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text("Não lembra a data? Deixe dia e mês em branco.", color=COR_TEXTO_FRACO, size=11, expand=True),
                self._pill_btn("📅 Hoje", COR_BORDA, color=COR_TEXTO, height=26, on_click=_usar_hoje),
            ],
        )
        c_cinema = ft.TextField(label="Cinema (opcional)", value=cinema_ini, bgcolor=COR_BG, color="white", dense=True)
        c_preco = ft.TextField(
            label="Preço do ingresso (opcional)",
            value=f"{preco_ini:.2f}".replace(".", ",") if preco_ini is not None else "",
            prefix=ft.Text("R$ "),
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            dense=True,
        )
        chk_assistido = ft.Checkbox(label="Marcar como assistido em Meus Filmes", value=True, visible=sessao is None)
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        controles = [
            ft.Text(
                filme.get("title", ""),
                color=COR_DESTAQUE,
                weight=ft.FontWeight.BOLD,
                size=14,
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
            )
        ]
        if sessao is None and vezes:
            controles.append(
                ft.Text(
                    f"🔁 Você já registrou este filme {vezes}x. Esta será a {vezes + 1}ª vez!",
                    color=COR_NOTA_PESSOAL,
                    size=12,
                    weight=ft.FontWeight.BOLD,
                )
            )
        controles += [linha_data, ajuda_data, c_cinema, c_preco, chk_assistido, lbl_erro]

        def _erro(msg):
            lbl_erro.value, lbl_erro.visible = msg, True
            self.page.update()

        def _voltar(e=None):
            self.page.pop_dialog()
            if sessao:
                self._abrir_cinema_do_ano(ano_ini)
            elif not de_detalhe:
                self._abrir_busca_cinema(ano)

        def _remover(e):
            remover_sessao_cinema(sessao["sessao_id"])
            self.page.pop_dialog()
            self._notificar(f"🗑️ Sessão de {filme.get('title', '')} removida.", COR_BORDA)
            self._abrir_cinema_do_ano(ano_ini)

        def _salvar(e):
            txt_dia = (c_dia.value or "").strip()
            if txt_dia and not txt_dia.isdigit():
                _erro("Dia inválido: use só o número (ex.: 15).")
                return
            try:
                data = montar_data_sessao(
                    int(dd_ano.value or hoje.year),
                    int(dd_mes.value or 0) or None,
                    int(txt_dia) if txt_dia else None,
                )
            except ValueError as ex:
                _erro(str(ex))
                return
            ano_sessao, mes_sessao, dia_sessao = partes_data_sessao(data)
            try:
                preco = ler_preco(c_preco.value)
            except ValueError:
                _erro("Preço inválido. Exemplo: 32,50")
                return
            cinema = (c_cinema.value or "").strip()

            if sessao:
                atualizar_sessao_cinema(sessao["sessao_id"], data=data, cinema=cinema, preco=preco)
                self.page.pop_dialog()
                self._notificar("✅ Sessão atualizada!", COR_BOTAO)
                self._abrir_cinema_do_ano(ano_sessao)
                return

            marcar = bool(chk_assistido.value)
            self.page.pop_dialog()
            self._set_status("🍿 Registrando sua ida ao cinema...", COR_DESTAQUE, carregando=True)

            def _exec():
                det = detalhes
                if det is None:
                    try:
                        det = _api_get(f"/movie/{filme.get('id')}")
                    except Exception:
                        det = {}  # sem internet: salva assim mesmo, com a duração padrão
                nova = registrar_sessao_cinema(filme, data, cinema, preco, det)
                if marcar:
                    campos = {"assistido": True, "duracao": nova["duracao"]}
                    if mes_sessao and not obter_campo_favorito(filme.get("id"), "assistido"):
                        campos["assistido_em"] = f"{ano_sessao:04d}-{mes_sessao:02d}-{dia_sessao or 1:02d} 20:00"
                    atualizar_favorito(
                        filme.get("id"),
                        {**filme, "generos": nova["generos"], "paises": nova["paises"]},
                        **{k: v for k, v in campos.items() if v not in (None, "")},
                    )
                    self._atualizar_lista_favoritos()
                vez = vezes + 1
                msg = f"🍿 {filme.get('title', '')} registrado" + (f" ({vez}ª vez)" if vez > 1 else "") + "!"
                if de_detalhe:
                    self._notificar(msg, COR_BOTAO)
                    self._reconstruir_detalhe_ui()
                else:
                    self._set_status(msg, COR_BOTAO)
                    self._abrir_busca_cinema(ano_sessao, aviso=f"✅ {msg} Busque o próximo ou veja as estatísticas.")

            self.page.run_thread(_exec)

        acoes = [ft.TextButton(content="Voltar" if (sessao or not de_detalhe) else "Cancelar", on_click=_voltar)]
        if sessao:
            acoes.append(self._pill_btn("🗑️ Remover", COR_FAVORITO, height=34, on_click=_remover))
        acoes.append(self._pill_btn("💾 Salvar" if sessao else "🍿 Registrar", COR_BOTAO, height=34, on_click=_salvar))
        self._abrir_dialogo(
            "✏️ Editar sessão" if sessao else "🍿 Vi no cinema",
            ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, spacing=8, controls=controles),
            acoes=acoes,
            fechar=None,
        )

    def _gerar_card_cinema(self, r):
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar a imagem.", COR_FAVORITO)
            return
        self.page.pop_dialog()
        filme, _ = destaque_cinema(r)
        self._set_status("📸 Montando o card do seu ano no cinema...", "#e11d48", carregando=True)

        def _exec():
            try:
                pbytes = baixar_imagem(filme.get("poster_path"), POSTER_HD) if filme else None
                img = gerar_cinema_ano_png(r, pbytes)
                self._set_status("📸 Card pronto!", COR_BOTAO)
                self._exibir_preview_imagem(
                    titulo=f"🎦 Seu {r['ano']} no Cinema",
                    img_pil=img,
                    png_bytes=imagem_png(img),
                    nome_arquivo=f"cinema_{r['ano']}.png",
                )
            except Exception as e:
                self._tratar_erro(e, "Não foi possível gerar o card do cinema.")

        self.page.run_thread(_exec)

    def _filme_aleatorio(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes aos seus favoritos primeiro!", COR_FAVORITO)
            return

        generos_set = set()
        for f in favoritos:
            gens = f.get("generos") or [
                _GENEROS_POR_ID[gid] for gid in f.get("genre_ids", []) if gid in _GENEROS_POR_ID
            ]
            for g in gens:
                if g:
                    generos_set.add(g)
        opcoes_generos = ["Todos"] + sorted(generos_set, key=str.lower)
        opcoes_tags = ["Todas"] + obter_todas_etiquetas()

        dd_duracao = ft.Dropdown(
            label="⏱️ Duração",
            width=135,
            value="0",
            text_size=12,
            dense=True,
            options=[
                ft.DropdownOption(key="0", text="Qualquer"),
                ft.DropdownOption(key="100", text="Até 1h40"),
                ft.DropdownOption(key="120", text="Até 2h00"),
                ft.DropdownOption(key="140", text="Até 2h20"),
                ft.DropdownOption(key="165", text="Até 2h45"),
            ],
        )
        dd_genero = ft.Dropdown(
            label="🎭 Gênero",
            width=135,
            value="Todos",
            text_size=12,
            dense=True,
            options=[ft.DropdownOption(key=g, text=g) for g in opcoes_generos],
        )
        dd_etiqueta = ft.Dropdown(
            label="🏷️ Etiqueta",
            width=135,
            value="Todas",
            text_size=12,
            dense=True,
            options=[ft.DropdownOption(key=t, text=t) for t in opcoes_tags],
        )
        dd_nota = ft.Dropdown(
            label="⭐ Nota TMDB",
            width=135,
            value="0",
            text_size=12,
            dense=True,
            options=[
                ft.DropdownOption(key="0", text="Qualquer"),
                ft.DropdownOption(key="6.5", text="6.5+"),
                ft.DropdownOption(key="7.0", text="7.0+"),
                ft.DropdownOption(key="7.5", text="7.5+"),
                ft.DropdownOption(key="8.0", text="8.0+"),
            ],
        )
        chk_assistidos = ft.Checkbox(
            label="Incluir já assistidos (para rever)",
            value=False,
        )
        lbl_contagem = ft.Text("", color=COR_DESTAQUE, size=12, weight=ft.FontWeight.BOLD)

        def _filtrar_candidatos():
            incluir_ass = bool(chk_assistidos.value)
            dur_max = int(dd_duracao.value or "0")
            gen_sel = dd_genero.value or "Todos"
            tag_sel = dd_etiqueta.value or "Todas"
            nota_min = float(dd_nota.value or "0")

            lista = list(favoritos) if incluir_ass else [f for f in favoritos if not f.get("assistido", False)]
            if dur_max > 0:
                lista = [f for f in lista if (f.get("duracao") or 115) <= dur_max]
            if gen_sel != "Todos":
                lista = [
                    f
                    for f in lista
                    if gen_sel
                    in (
                        f.get("generos")
                        or [_GENEROS_POR_ID[gid] for gid in f.get("genre_ids", []) if gid in _GENEROS_POR_ID]
                    )
                ]
            if tag_sel != "Todas":
                lista = [f for f in lista if tag_sel in (f.get("etiquetas") or [])]
            if nota_min > 0:
                lista = [f for f in lista if (f.get("vote_average") or 0) >= nota_min]
            return lista

        def _atualizar_contagem(e=None):
            cands = _filtrar_candidatos()
            if cands:
                lbl_contagem.value = f"🎬 {len(cands)} filme(s) compatível(is) para o sorteio"
                lbl_contagem.color = "#4ade80"
            else:
                lbl_contagem.value = "⚠️ Nenhum filme combina com esses filtros."
                lbl_contagem.color = COR_FAVORITO
            try:
                self.page.update()
            except Exception:
                pass

        dd_duracao.on_select = _atualizar_contagem
        dd_genero.on_select = _atualizar_contagem
        dd_etiqueta.on_select = _atualizar_contagem
        dd_nota.on_select = _atualizar_contagem
        chk_assistidos.on_change = _atualizar_contagem
        _atualizar_contagem()

        def _sortear_filtrado(e):
            cands = _filtrar_candidatos()
            if not cands:
                self._notificar("Relaxe algum filtro para encontrar filmes!", COR_FAVORITO)
                return
            escolhido = random.choice(cands)
            self.page.pop_dialog()
            self._notificar(f"🎲 Sorteado: {escolhido.get('title', '')}", COR_DESTAQUE)
            self._carregar_detalhes(escolhido, de_favoritos=True)

        def _sortear_rapido(e):
            pool = [f for f in favoritos if not f.get("assistido", False)] or favoritos
            escolhido = random.choice(pool)
            self.page.pop_dialog()
            self._notificar(f"🎲 Sorteado: {escolhido.get('title', '')}", COR_DESTAQUE)
            self._carregar_detalhes(escolhido, de_favoritos=True)

        self._abrir_dialogo(
            ft.Text("🎯 Sorteio Inteligente", weight=ft.FontWeight.BOLD, color="white", size=17),
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text(
                        "Escolha o que cabe no seu tempo e humor de hoje:",
                        color=COR_TEXTO_FRACO,
                        size=12,
                    ),
                    ft.Row(wrap=True, spacing=8, run_spacing=8, controls=[dd_duracao, dd_genero]),
                    ft.Row(wrap=True, spacing=8, run_spacing=8, controls=[dd_etiqueta, dd_nota]),
                    chk_assistidos,
                    lbl_contagem,
                ],
            ),
            acoes=[
                self._pill_btn("⚡ Rápido", COR_BORDA, color="white", height=34, on_click=_sortear_rapido),
                self._pill_btn("🎲 Sortear!", COR_DESTAQUE, color="white", height=34, on_click=_sortear_filtrado),
            ],
            fechar="Cancelar",
        )

    def _abrir_mata_mata(self):
        favoritos = carregar_favoritos()
        if len(favoritos) < 2:
            self._notificar("Adicione pelo menos 2 filmes em Meus Filmes para jogar o Mata-Mata!", COR_FAVORITO)
            return

        nao_assistidos = [f for f in favoritos if not f.get("assistido", False)]
        pool_base = nao_assistidos if len(nao_assistidos) >= 2 else favoritos
        tam_chave = 8 if len(pool_base) >= 8 else (4 if len(pool_base) >= 4 else 2)

        estado = {
            "rodada": random.sample(pool_base, tam_chave),
            "vencedores": [],
            "par_idx": 0,
        }

        lbl_fase = ft.Text(
            "",
            color=COR_DESTAQUE,
            size=12,
            weight=ft.FontWeight.BOLD,
            text_align=ft.TextAlign.CENTER,
        )
        area_duelo = ft.Column(
            tight=True,
            spacing=8,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )

        def _reiniciar_chave(e=None):
            estado["rodada"] = random.sample(pool_base, tam_chave)
            estado["vencedores"] = []
            estado["par_idx"] = 0
            _renderizar()
            self.page.update()

        def _escolher(filme_escolhido):
            estado["vencedores"].append(filme_escolhido)
            estado["par_idx"] += 2
            if estado["par_idx"] >= len(estado["rodada"]):
                estado["rodada"] = list(estado["vencedores"])
                estado["vencedores"] = []
                estado["par_idx"] = 0
            _renderizar()
            self.page.update()

        def _card_competidor(filme):
            poster_path = filme.get("poster_path")
            ano = (filme.get("release_date") or "")[:4] or "—"
            nota = filme.get("nota_pessoal") or filme.get("vote_average", 0)
            if poster_path:
                img = ft.Image(
                    src=f"{POSTER_THUMB}{poster_path}",
                    width=92,
                    height=138,
                    fit=ft.BoxFit.COVER,
                    border_radius=10,
                )
            else:
                img = ft.Container(
                    width=92,
                    height=138,
                    bgcolor=COR_BORDA,
                    border_radius=10,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text("🎬", size=24),
                )

            return ft.Container(
                expand=True,
                bgcolor=COR_BG,
                border=ft.Border.all(1, COR_BORDA),
                border_radius=12,
                padding=6,
                ink=True,
                on_click=lambda e, f=filme: _escolher(f),
                content=ft.Column(
                    tight=True,
                    spacing=5,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        img,
                        ft.Text(
                            filme.get("title", "Sem título"),
                            color="white",
                            weight=ft.FontWeight.BOLD,
                            size=11,
                            max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.Text(
                            f"({ano}) • ★ {nota:.1f}",
                            color="#f0c040",
                            size=10,
                            weight=ft.FontWeight.BOLD,
                        ),
                        self._pill_btn(
                            "Escolher",
                            COR_BOTAO,
                            color="white",
                            height=28,
                            on_click=lambda e, f=filme: _escolher(f),
                        ),
                    ],
                ),
            )

        def _renderizar():
            rodada = estado["rodada"]
            if len(rodada) == 1:
                campeao = rodada[0]
                lbl_fase.value = "🏆 TEMOS O VENCEDOR DA NOITE!"
                lbl_fase.color = "#f0c040"
                poster_path = campeao.get("poster_path")
                ano = (campeao.get("release_date") or "")[:4] or "—"
                nota = campeao.get("nota_pessoal") or campeao.get("vote_average", 0)
                sinopse = (campeao.get("overview") or "").strip()
                if len(sinopse) > 140:
                    sinopse = sinopse[:140] + "..."

                poster_w = (
                    ft.Image(
                        src=f"{POSTER_BASE}{poster_path}",
                        width=125,
                        height=188,
                        fit=ft.BoxFit.COVER,
                        border_radius=12,
                    )
                    if poster_path
                    else ft.Container(
                        width=125,
                        height=188,
                        bgcolor=COR_BORDA,
                        border_radius=12,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Text("🏆", size=34),
                    )
                )

                def _abrir_vencedor(ev):
                    self.page.pop_dialog()
                    self._carregar_detalhes(campeao, de_favoritos=True)

                area_duelo.controls = [
                    poster_w,
                    ft.Text(
                        f"{campeao.get('title', '')} ({ano})",
                        color="white",
                        weight=ft.FontWeight.BOLD,
                        size=15,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(f"★ {nota:.1f}/10", color="#f0c040", weight=ft.FontWeight.BOLD, size=14),
                    ft.Text(
                        sinopse or "Prepare a pipoca! Esse venceu todos os duelos.",
                        color=COR_TEXTO_FRACO,
                        size=12,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        wrap=True,
                        spacing=8,
                        run_spacing=6,
                        controls=[
                            self._pill_btn("🎬 Ver Detalhes", COR_BOTAO, height=34, on_click=_abrir_vencedor),
                            self._pill_btn("🔄 Novo Torneio", COR_DESTAQUE, height=34, on_click=_reiniciar_chave),
                        ],
                    ),
                ]
                return

            idx = estado["par_idx"]
            total_jogos = len(rodada) // 2
            jogo_atual = (idx // 2) + 1
            if len(rodada) == 8:
                nome_fase = f"⚔️ Quartas ({jogo_atual}/{total_jogos})"
            elif len(rodada) == 4:
                nome_fase = f"🔥 Semifinal ({jogo_atual}/{total_jogos})"
            else:
                nome_fase = "🏆 GRANDE FINAL!"

            lbl_fase.value = f"{nome_fase} — Qual você prefere assistir?"
            lbl_fase.color = COR_DESTAQUE

            fa, fb = rodada[idx], rodada[idx + 1]
            area_duelo.controls = [
                ft.Row(
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        _card_competidor(fa),
                        ft.Container(
                            bgcolor="#e11d48",
                            border_radius=14,
                            padding=ft.Padding.symmetric(horizontal=5, vertical=3),
                            content=ft.Text("VS", color="white", weight=ft.FontWeight.BOLD, size=10),
                        ),
                        _card_competidor(fb),
                    ],
                )
            ]

        _renderizar()

        self._abrir_dialogo(
            "⚔️ Mata-Mata de Filmes",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[lbl_fase, area_duelo],
            ),
        )

    def _gerar_card_wrapped(self, favoritos=None):
        if favoritos is None:
            favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes aos seus favoritos primeiro!", COR_FAVORITO)
            return
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar a Retrospectiva.", COR_FAVORITO)
            return

        ranking = sorted(
            favoritos,
            key=lambda f: (
                f.get("nota_pessoal") is not None,
                f.get("nota_pessoal") or 0,
                f.get("assistido", False),
                f.get("vote_average", 0),
            ),
            reverse=True,
        )
        top1 = ranking[0] if ranking else {}
        nome_arquivo = f"wrapped_{datetime.now():%Y%m%d}.png"
        self._set_status("🏆 Gerando seu Cinema Wrapped...", "#a855f7", carregando=True)

        def _exec():
            try:
                pbytes = baixar_imagem(top1.get("poster_path"), POSTER_HD)
                img = gerar_wrapped_png(favoritos, pbytes, resumo_series())
                png_bytes = imagem_png(img)
                self._set_status("🏆 Cinema Wrapped pronto!", COR_BOTAO)
                self._exibir_preview_imagem(
                    titulo="🏆 Seu Cinema Wrapped está Pronto!",
                    img_pil=img,
                    png_bytes=png_bytes,
                    nome_arquivo=nome_arquivo,
                )
            except Exception as e:
                self._tratar_erro(e, "Não foi possível gerar a Retrospectiva Wrapped.")

        self.page.run_thread(_exec)

    def _abrir_card_status(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes aos seus favoritos primeiro!", COR_FAVORITO)
            return
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar o card.", COR_FAVORITO)
            return

        grupo_modo = ft.RadioGroup(
            value="wrapped",
            content=ft.Column(
                tight=True,
                controls=[
                    ft.Radio(value="wrapped", label="✨ Retrospectiva / Cinema Wrapped (Completo)"),
                    ft.Radio(value="tierlist", label="👑 Tier List Cinéfila (S / A / B / C / D)"),
                    ft.Radio(value="batalha", label="🃏 Batalha Comparativa 1x1 (Enquete)"),
                    ft.Radio(value="top4", label="🏆 Meu Top 4 (Maiores Notas)"),
                    ft.Radio(value="ultimos", label="🎬 Últimos 4 Assistidos"),
                    ft.Radio(value="quero", label="🍿 4 Quero Assistir (Sorteio)"),
                ],
            ),
        )

        def _disparar(e):
            modo = grupo_modo.value or "wrapped"
            self.page.pop_dialog()
            if modo == "wrapped":
                self._gerar_card_wrapped(favoritos)
            elif modo == "tierlist":
                self._abrir_tierlist_card()
            elif modo == "batalha":
                self._abrir_batalha_card()
            else:
                self._gerar_card_status(favoritos, modo)

        self._abrir_dialogo(
            "📸 Cards para Status / Stories",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text("Escolha o estilo de card 1080×1920 para gerar:", color=COR_TEXTO_FRACO, size=12),
                    grupo_modo,
                ],
            ),
            acoes=[
                self._pill_btn(
                    "📸 Continuar",
                    "#f59e0b",
                    color="#111111",
                    height=36,
                    on_click=_disparar,
                ),
            ],
            fechar="Cancelar",
        )

    def _gerar_card_status(self, favoritos, modo):
        assistidos = [f for f in favoritos if f.get("assistido", False)]
        if modo == "top4":
            base = sorted(
                favoritos,
                key=lambda f: (
                    f.get("nota_pessoal") is not None,
                    f.get("nota_pessoal") or 0,
                    f.get("vote_average", 0),
                ),
                reverse=True,
            )[:4]
            titulo_card = "MEU TOP 4 FILMES"
            subtitulo = "Os filmes mais bem avaliados da minha lista"
        elif modo == "ultimos":
            fonte = assistidos or favoritos
            base = sorted(fonte, key=lambda f: f.get("assistido_em") or "", reverse=True)[:4]
            titulo_card = "ÚLTIMOS ASSISTIDOS"
            subtitulo = "Sessões recentes registradas na minha lista"
        else:
            nao_ass = [f for f in favoritos if not f.get("assistido", False)] or favoritos
            base = random.sample(nao_ass, min(4, len(nao_ass)))
            titulo_card = "PRÓXIMAS SESSÕES"
            subtitulo = "Filmes da minha lista para assistir em breve"

        minutos = sum(f.get("duracao") or 115 for f in assistidos)
        notas_p = [f["nota_pessoal"] for f in favoritos if f.get("nota_pessoal") is not None]
        media_str = f"   •   ★ MÉDIA {sum(notas_p) / len(notas_p):.1f}".replace(".", ",") if notas_p else ""
        rodape_txt = f"★ {len(assistidos)} ASSISTIDOS   •   {minutos // 60}h DE CINEMA{media_str}"
        nome_arquivo = f"status_{modo}_{datetime.now():%Y%m%d}.png"
        self._gerar_vitrine_bg(base, titulo_card, subtitulo, rodape_txt, nome_arquivo, "📸 Seu Card Top 4 está Pronto!")

    def _abrir_batalha_card(self):
        favoritos = carregar_favoritos()
        if len(favoritos) < 2:
            self._notificar("Adicione pelo menos 2 filmes em Meus Filmes para criar uma Batalha 1x1!", COR_FAVORITO)
            return
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar a Batalha.", COR_FAVORITO)
            return

        ordenados = sorted(favoritos, key=lambda f: (f.get("title") or "").lower())
        mapa_id = {str(f["id"]): f for f in ordenados if f.get("id")}
        opcoes_dd = [
            ft.DropdownOption(
                key=str(f["id"]),
                text=f"{(f.get('title') or 'Filme')[:28]} ({(f.get('release_date') or '—')[:4]})",
            )
            for f in ordenados
            if f.get("id")
        ]

        dd_f1 = ft.Dropdown(
            label="🥊 Filme 1 (Esquerda)",
            width=270,
            value=opcoes_dd[0].key,
            text_size=12,
            dense=True,
            options=opcoes_dd,
        )
        dd_f2 = ft.Dropdown(
            label="🥊 Filme 2 (Direita)",
            width=270,
            value=opcoes_dd[min(1, len(opcoes_dd) - 1)].key,
            text_size=12,
            dense=True,
            options=opcoes_dd,
        )
        dd_venc = ft.Dropdown(
            label="👑 Destacar Vencedor?",
            width=270,
            value="0",
            text_size=12,
            dense=True,
            options=[
                ft.DropdownOption(key="0", text="Enquete aberta (Sem vencedor)"),
                ft.DropdownOption(key="1", text="Destacar Filme 1 como Meu Favorito"),
                ft.DropdownOption(key="2", text="Destacar Filme 2 como Meu Favorito"),
            ],
        )

        def _sortear_dupla(ev):
            a, b = random.sample(opcoes_dd, 2)
            dd_f1.value = a.key
            dd_f2.value = b.key
            self.page.update()

        def _confirmar_batalha(ev):
            f1 = mapa_id.get(dd_f1.value or "")
            f2 = mapa_id.get(dd_f2.value or "")
            if not f1 or not f2 or f1.get("id") == f2.get("id"):
                self._notificar("Escolha 2 filmes diferentes para a Batalha!", COR_FAVORITO)
                return
            venc = int(dd_venc.value or "0")
            self.page.pop_dialog()
            self._set_status("🃏 Gerando Card de Batalha 1080×1920...", "#f97316", carregando=True)

            def _exec():
                try:
                    bytes_list = []
                    for fm in (f1, f2):
                        pb = baixar_imagem(fm.get("poster_path"))
                        bytes_list.append(pb)
                    img = gerar_batalha_png(f1, bytes_list[0], f2, bytes_list[1], venc)
                    png_bytes = imagem_png(img)
                    nome_arq = f"batalha_{datetime.now():%Y%m%d_%H%M}.png"
                    self._set_status("🃏 Card de Batalha pronto!", COR_BOTAO)
                    self._exibir_preview_imagem(
                        titulo="🃏 Sua Batalha 1x1 está Pronta!",
                        img_pil=img,
                        png_bytes=png_bytes,
                        nome_arquivo=nome_arq,
                    )
                except Exception as ex:
                    self._tratar_erro(ex, "Não foi possível gerar o card de Batalha.")

            self.page.run_thread(_exec)

        self._abrir_dialogo(
            "🃏 Card Batalha Comparativa",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Text(
                        "Compare 2 filmes lado a lado em 1080×1920 para postar nos Stories / Status:",
                        color=COR_TEXTO_FRACO,
                        size=12,
                    ),
                    dd_f1,
                    dd_f2,
                    dd_venc,
                    self._pill_btn("🎲 Sortear 2 Filmes", COR_BORDA, color="white", height=30, on_click=_sortear_dupla),
                ],
            ),
            acoes=[
                self._pill_btn("🃏 Gerar Batalha", "#f97316", color="white", height=36, on_click=_confirmar_batalha),
            ],
            fechar="Cancelar",
        )

    def _abrir_noite_tematica(self):
        favoritos = carregar_favoritos()
        if len(favoritos) < 2:
            self._notificar("Adicione pelo menos 2 filmes em Meus Filmes para sortear uma Noite Temática!", COR_FAVORITO)
            return

        nao_assistidos = [f for f in favoritos if not f.get("assistido", False)]
        pool_pref = nao_assistidos if len(nao_assistidos) >= 2 else favoritos

        def _gens_de(fm):
            return set(
                fm.get("generos")
                or [_GENEROS_POR_ID[gid] for gid in fm.get("genre_ids", []) if gid in _GENEROS_POR_ID]
            )

        temas_def = [
            (
                "🌌 Viagem Sci-Fi & Fantasia",
                "Mundos extraordinários, futuros distantes e imaginação sem limites",
                lambda f: bool(_gens_de(f) & {"Ficção científica", "Fantasia"}),
            ),
            (
                "😱 Tensão da Meia-Noite",
                "Suspense, mistério e sustos para assistir no escuro",
                lambda f: bool(_gens_de(f) & {"Terror", "Thriller", "Mistério"}),
            ),
            (
                "💥 Adrenalina Pura",
                "Ação explosiva, perseguições e grandes aventuras",
                lambda f: bool(_gens_de(f) & {"Ação", "Aventura", "Crime", "Guerra"}),
            ),
            (
                "😂 Sessão Pipoca & Risadas",
                "Leveza, humor e animação para relaxar",
                lambda f: bool(_gens_de(f) & {"Comédia", "Animação", "Família", "Música"}),
            ),
            (
                "🎭 Grandes Histórias & Emoção",
                "Dramas intensos, romances e atuações memoráveis",
                lambda f: bool(_gens_de(f) & {"Drama", "Romance", "História", "Documentário"}),
            ),
            (
                "⚡ Dose Rápida (Filmes Curtos)",
                "Filmes enxutos de até 1h45 para caber em qualquer noite",
                lambda f: (f.get("duracao") or 105) <= 105,
            ),
            (
                "🌟 Aclamação da Crítica",
                "Apenas filmes com nota alta (7.5+ no TMDB)",
                lambda f: (f.get("vote_average") or 0) >= 7.5,
            ),
            (
                "🕰️ Sessão Clássicos & Nostalgia",
                "Viagem no tempo com filmes lançados até os anos 2000",
                lambda f: ((f.get("release_date") or "9999")[:4].isdigit() and int((f["release_date"])[:4]) <= 2005),
            ),
        ]

        estado_nt = {"qtd": 2, "combo": [], "titulo_tema": "", "desc_tema": ""}
        area_combo = ft.Column(tight=True, spacing=8)

        btn_dupla = self._pill_btn("🍿 Sessão Dupla (2)", COR_DESTAQUE, color="white", height=28)
        btn_tripla = self._pill_btn("🎬 Sessão Tripla (3)", COR_BORDA, color="white", height=28)

        def _sortear_combo(e=None):
            k = min(estado_nt["qtd"], len(favoritos))
            temas_validos = []
            for tit, desc, fn in temas_def:
                cands = [f for f in pool_pref if fn(f)]
                if len(cands) < k:
                    cands = [f for f in favoritos if fn(f)]
                if len(cands) >= k:
                    temas_validos.append((tit, desc, cands))

            if temas_validos:
                tit, desc, cands = random.choice(temas_validos)
                escolhidos = random.sample(cands, k)
            else:
                tit = "🎲 Mix Surpresa da Sua Lista"
                desc = "Combinação especial selecionada entre os seus favoritos"
                escolhidos = random.sample(pool_pref if len(pool_pref) >= k else favoritos, k)

            estado_nt["combo"] = escolhidos
            estado_nt["titulo_tema"] = tit
            estado_nt["desc_tema"] = desc
            _renderizar_nt()

        def _ir_maratona(ev):
            combo_atual = list(estado_nt["combo"])
            self.page.pop_dialog()
            self._abrir_planejador_maratona(pre_selecionados=combo_atual)

        def _renderizar_nt():
            combo = estado_nt["combo"]
            mins_totais = sum(f.get("duracao") or 115 for f in combo)
            h_tot, m_tot = divmod(mins_totais, 60)

            controles_c = [
                ft.Container(
                    bgcolor="#111827",
                    border=ft.Border.all(1, "#ec4899"),
                    border_radius=10,
                    padding=10,
                    content=ft.Column(
                        tight=True,
                        spacing=3,
                        controls=[
                            ft.Text(estado_nt["titulo_tema"], color="#f472b6", weight=ft.FontWeight.BOLD, size=14),
                            ft.Text(estado_nt["desc_tema"], color=COR_TEXTO_FRACO, size=11),
                            ft.Text(
                                f"⏱️ Tempo total: {h_tot}h {m_tot:02d}m ({len(combo)} filmes)",
                                color="#4ade80",
                                weight=ft.FontWeight.BOLD,
                                size=12,
                            ),
                        ],
                    ),
                )
            ]

            for idx, fm in enumerate(combo, 1):
                ano = (fm.get("release_date") or "")[:4] or "—"
                dur = formatar_duracao(fm.get("duracao") or 115)
                nota = fm.get("nota_pessoal") or fm.get("vote_average", 0)
                controles_c.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=9,
                        ink=True,
                        on_click=lambda ev, f_obj=fm: (
                            self.page.pop_dialog(),
                            self._carregar_detalhes(f_obj, de_favoritos=True),
                        ),
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Column(
                                    tight=True,
                                    spacing=2,
                                    expand=True,
                                    controls=[
                                        ft.Text(
                                            f"{idx}. {fm.get('title', '')} ({ano})",
                                            color="white",
                                            weight=ft.FontWeight.BOLD,
                                            size=13,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                        ),
                                        ft.Text(f"⏱️ {dur}  •  ★ {nota:.1f}", color=COR_TEXTO_FRACO, size=11),
                                    ],
                                ),
                                ft.Icon(ft.Icons.CHEVRON_RIGHT, color=COR_DESTAQUE, size=18),
                            ],
                        ),
                    )
                )

            controles_c.append(
                ft.Row(
                    wrap=True,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=8,
                    run_spacing=6,
                    controls=[
                        self._pill_btn("🔄 Outro Tema", COR_DESTAQUE, color="white", height=34, on_click=_sortear_combo),
                        self._pill_btn("⏱️ Calcular Horários", "#3b82f6", color="white", height=34, on_click=_ir_maratona),
                    ],
                )
            )
            area_combo.controls = controles_c
            try:
                self.page.update()
            except Exception:
                pass

        def _mudar_qtd(q: int):
            estado_nt["qtd"] = q
            btn_dupla.bgcolor = COR_DESTAQUE if q == 2 else COR_BORDA
            btn_tripla.bgcolor = COR_DESTAQUE if q == 3 else COR_BORDA
            _sortear_combo()

        btn_dupla.on_click = lambda e: _mudar_qtd(2)
        btn_tripla.on_click = lambda e: _mudar_qtd(3)

        _sortear_combo()
        self._abrir_dialogo(
            "🍿 Roleta: Noite Temática",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Row(alignment=ft.MainAxisAlignment.CENTER, spacing=6, controls=[btn_dupla, btn_tripla]),
                    area_combo,
                ],
            ),
        )

    def _abrir_planejador_maratona(self, pre_selecionados=None):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes em Meus Filmes para planejar uma maratona!", COR_FAVORITO)
            return

        if pre_selecionados:
            ids_sel = [f.get("id") for f in pre_selecionados if f.get("id")]
        else:
            nao_ass = [f for f in favoritos if not f.get("assistido", False)]
            base_ini = (nao_ass if len(nao_ass) >= 2 else favoritos)[:3]
            ids_sel = [f.get("id") for f in base_ini if f.get("id")]

        agora = datetime.now()
        c_inicio = ft.TextField(
            label="Início (hh:mm)",
            value=agora.strftime("%H:%M"),
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )
        c_pausa = ft.TextField(
            label="Pausa entre filmes (min)",
            value="15",
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            dense=True,
            expand=True,
        )

        area_cronograma = ft.Column(tight=True, spacing=5)
        estado_texto = {"whats": ""}

        def _calcular_cronograma(e=None):
            hora_str = (c_inicio.value or "").strip()
            pausa_str = (c_pausa.value or "0").strip()
            try:
                dt_ini = datetime.strptime(hora_str, "%H:%M")
                dt_cursor = datetime.now().replace(hour=dt_ini.hour, minute=dt_ini.minute, second=0, microsecond=0)
            except ValueError:
                dt_cursor = datetime.now()
            try:
                pausa_min = max(0, min(180, int(pausa_str)))
            except ValueError:
                pausa_min = 15

            mapa_fav = {f.get("id"): f for f in favoritos if f.get("id")}
            selecionados = [mapa_fav[fid] for fid in ids_sel if fid in mapa_fav]

            if not selecionados:
                area_cronograma.controls = [
                    ft.Text("Marque pelo menos 1 filme abaixo para calcular os horários.", color=COR_FAVORITO, size=12)
                ]
                estado_texto["whats"] = ""
                try:
                    self.page.update()
                except Exception:
                    pass
                return

            from datetime import timedelta

            linhas_ui = []
            linhas_zap = ["🍿 *CRONOGRAMA DA MARATONA DE FILMES*"]
            dt_primeiro = dt_cursor
            mins_acumulados = 0

            for idx, fm in enumerate(selecionados, 1):
                dur = int(fm.get("duracao") or 115)
                dt_fim = dt_cursor + timedelta(minutes=dur)
                h_ini_s = dt_cursor.strftime("%H:%M")
                h_fim_s = dt_fim.strftime("%H:%M")
                mins_acumulados += dur
                linhas_ui.append(
                    ft.Text(
                        f"🎬 {idx}. {h_ini_s} → {h_fim_s} • {fm.get('title', '')} ({formatar_duracao(dur)})",
                        color="white",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    )
                )
                linhas_zap.append(f"🎬 *{h_ini_s} - {h_fim_s}* • {fm.get('title', '')} ({formatar_duracao(dur)})")
                dt_cursor = dt_fim
                if idx < len(selecionados) and pausa_min > 0:
                    dt_pos_pausa = dt_cursor + timedelta(minutes=pausa_min)
                    mins_acumulados += pausa_min
                    linhas_ui.append(
                        ft.Text(
                            f"   🍿 {dt_cursor:%H:%M} → {dt_pos_pausa:%H:%M} • Pausa / Pipoca ({pausa_min} min)",
                            color=COR_TEXTO_FRACO,
                            size=11,
                        )
                    )
                    dt_cursor = dt_pos_pausa

            h_tot, m_tot = divmod(mins_acumulados, 60)
            resumo_fim = f"🏁 Término às {dt_cursor:%H:%M} • Total: {h_tot}h {m_tot:02d}m ({len(selecionados)} filme(s))"
            linhas_ui.append(ft.Text(resumo_fim, color="#4ade80", weight=ft.FontWeight.BOLD, size=12))
            linhas_zap.append(f"\n{resumo_fim} (Início às {dt_primeiro:%H:%M})")
            estado_texto["whats"] = "\n".join(linhas_zap)
            area_cronograma.controls = linhas_ui
            try:
                self.page.update()
            except Exception:
                pass

        c_inicio.on_change = _calcular_cronograma
        c_pausa.on_change = _calcular_cronograma

        def _toggle_filme_maratona(fid, marcado: bool):
            if marcado and fid not in ids_sel:
                ids_sel.append(fid)
            elif not marcado and fid in ids_sel:
                ids_sel.remove(fid)
            _calcular_cronograma()

        lista_checks = []
        for fm in favoritos:
            fid = fm.get("id")
            if not fid:
                continue
            dur_s = formatar_duracao(fm.get("duracao") or 115)
            lista_checks.append(
                ft.Checkbox(
                    label=f"{(fm.get('title') or '')[:26]} ({dur_s})",
                    value=(fid in ids_sel),
                    on_change=lambda e, id_f=fid: _toggle_filme_maratona(id_f, bool(e.control.value)),
                )
            )

        async def _copiar_cronograma(e):
            txt = estado_texto.get("whats", "")
            if not txt:
                return
            try:
                await self.clipboard.set(txt)
                self._notificar("📋 Cronograma da maratona copiado pro WhatsApp!", COR_BOTAO)
            except Exception:
                try:
                    await self.share.share_text(txt, title="Cronograma da Maratona")
                except Exception:
                    pass

        _calcular_cronograma()
        self._abrir_dialogo(
            "⏱️ Planejador de Maratona",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Row(spacing=8, controls=[c_inicio, c_pausa]),
                    ft.Container(
                        bgcolor="#111827",
                        border=ft.Border.all(1, "#3b82f6"),
                        border_radius=10,
                        padding=10,
                        content=area_cronograma,
                    ),
                    ft.Text("Selecione os filmes da sessão:", color=COR_TEXTO_FRACO, size=12, weight=ft.FontWeight.BOLD),
                    ft.Container(
                        height=165,
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=6,
                        content=ft.ListView(spacing=2, controls=lista_checks),
                    ),
                ],
            ),
            acoes=[
                self._pill_btn("📋 Copiar p/ WhatsApp", COR_BOTAO, color="white", height=34, on_click=_copiar_cronograma),
            ],
        )

    def _abrir_passaporte(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes em Meus Filmes para abrir seu Passaporte!", COR_FAVORITO)
            return

        idioma_para_iso = {
            "en": "US",
            "pt": "BR",
            "ja": "JP",
            "ko": "KR",
            "fr": "FR",
            "es": "ES",
            "it": "IT",
            "de": "DE",
            "zh": "CN",
            "cn": "HK",
            "hi": "IN",
            "ru": "RU",
            "sv": "SE",
            "da": "DK",
            "no": "NO",
            "nl": "NL",
            "pl": "PL",
            "th": "TH",
        }

        area_passaporte = ft.ListView(spacing=8)

        def _renderizar_passaporte():
            favs_atuais = carregar_favoritos()
            assistidos = [f for f in favs_atuais if f.get("assistido", False)]
            fonte = assistidos if assistidos else favs_atuais

            paises_filmes = {}
            continentes = set()
            sem_pais_exato = 0

            for fm in fonte:
                codigos = list(fm.get("paises") or [])
                if not codigos:
                    sem_pais_exato += 1
                    lang = (fm.get("original_language") or "").lower()
                    if lang in idioma_para_iso:
                        codigos = [idioma_para_iso[lang]]
                    else:
                        codigos = ["US"]
                for iso in codigos:
                    band, nome_p, cont = _obter_info_pais(iso)
                    continentes.add(cont)
                    chave = (iso, band, nome_p, cont)
                    paises_filmes.setdefault(chave, []).append(fm)

            total_paises = len(paises_filmes)
            if total_paises >= 12:
                titulo_rank = "🌐 Embaixador Mundial do Cinema"
                cor_rk = "#f0c040"
            elif total_paises >= 7:
                titulo_rank = "✈️ Viajante Internacional"
                cor_rk = "#4ade80"
            elif total_paises >= 4:
                titulo_rank = "🧭 Explorador de Fronteiras"
                cor_rk = COR_DESTAQUE
            else:
                titulo_rank = "🧳 Turista de Sofá"
                cor_rk = COR_TEXTO

            controles_p = [
                ft.Container(
                    bgcolor="#111827",
                    border=ft.Border.all(1, "#14b8a6"),
                    border_radius=10,
                    padding=10,
                    content=ft.Column(
                        tight=True,
                        spacing=4,
                        controls=[
                            ft.Text(titulo_rank, color=cor_rk, weight=ft.FontWeight.BOLD, size=14),
                            ft.Text(
                                f"🌍 {total_paises} país(es) carimbado(s) • 🗺️ {len(continentes)} continente(s)",
                                color="white",
                                weight=ft.FontWeight.BOLD,
                                size=12,
                            ),
                            ft.Text(
                                f"Baseado em {len(fonte)} filme(s) {'assistido(s)' if assistidos else 'na sua lista'}.",
                                color=COR_TEXTO_FRACO,
                                size=11,
                            ),
                        ],
                    ),
                )
            ]

            if sem_pais_exato > 0 and api_key():
                controles_p.append(
                    self._pill_btn(
                        f"🔄 Atualizar países exatos no TMDB ({sem_pais_exato} filme(s))",
                        COR_BORDA,
                        color=COR_DESTAQUE,
                        height=30,
                        on_click=lambda e: _enriquecer_paises_bg(),
                    )
                )

            ordenados_p = sorted(paises_filmes.items(), key=lambda x: len(x[1]), reverse=True)
            total_ref = max(1, len(fonte))
            for (iso, band, nome_p, cont), lista_f in ordenados_p:
                qtd = len(lista_f)
                pct = (qtd / total_ref) * 100
                exemplos = ", ".join((f.get("title") or "")[:22] for f in lista_f[:3])
                if len(lista_f) > 3:
                    exemplos += f" (+{len(lista_f) - 3})"
                controles_p.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=9,
                        content=ft.Column(
                            tight=True,
                            spacing=4,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(
                                            f"{band} {nome_p} ({cont})",
                                            color="white",
                                            weight=ft.FontWeight.BOLD,
                                            size=13,
                                            expand=True,
                                        ),
                                        ft.Text(
                                            f"{qtd} filme(s) ({pct:.0f}%)",
                                            color="#14b8a6",
                                            weight=ft.FontWeight.BOLD,
                                            size=11,
                                        ),
                                    ],
                                ),
                                ft.ProgressBar(
                                    value=min(1.0, qtd / total_ref),
                                    color="#14b8a6",
                                    bgcolor=COR_CARD,
                                    bar_height=6,
                                ),
                                ft.Text(f"🎬 {exemplos}", color=COR_TEXTO_FRACO, size=11),
                            ],
                        ),
                    )
                )

            area_passaporte.controls = controles_p
            try:
                self.page.update()
            except Exception:
                pass

        def _enriquecer_paises_bg():
            self._notificar("🌍 Buscando países de origem no TMDB...", COR_DESTAQUE)

            def _exec():
                favs = carregar_favoritos()
                mudou = False
                for fm in favs:
                    if not fm.get("paises") and fm.get("id"):
                        try:
                            det = _api_get(f"/movie/{fm['id']}")
                            p_cods = [
                                c.get("iso_3166_1")
                                for c in det.get("production_countries", [])
                                if isinstance(c, dict) and c.get("iso_3166_1")
                            ] or list(det.get("origin_country") or [])
                            if p_cods:
                                fm["paises"] = p_cods
                                mudou = True
                            if det.get("runtime") and not fm.get("duracao"):
                                fm["duracao"] = det["runtime"]
                                mudou = True
                        except Exception:
                            pass
                if mudou:
                    salvar_favoritos(favs)
                _renderizar_passaporte()
                self._notificar("🌍 Passaporte atualizado com sucesso!", COR_BOTAO)

            self.page.run_thread(_exec)

        _renderizar_passaporte()
        self._abrir_dialogo(
            "🌍 Passaporte de Cinéfilo",
            ft.Container(
                height=380,
                content=area_passaporte,
            ),
        )

    def _abrir_tierlist_card(self):
        favoritos = carregar_favoritos()
        if not favoritos:
            self._notificar("Adicione filmes em Meus Filmes para montar sua Tier List!", COR_FAVORITO)
            return
        if not HAS_PIL:
            self._notificar("Biblioteca Pillow não encontrada para gerar a Tier List.", COR_FAVORITO)
            return

        tiers_meta = [
            ("S", "Obra-Prima", (255, 107, 107), "#ff6b6b"),
            ("A", "Excelente", (255, 159, 67), "#ff9f43"),
            ("B", "Muito Bom", (254, 202, 87), "#feca57"),
            ("C", "Mediano", (29, 209, 161), "#1dd1a1"),
            ("D", "Fraco", (84, 160, 255), "#54a0ff"),
        ]
        ordem_letras = [t[0] for t in tiers_meta]

        assistidos = [f for f in favoritos if f.get("assistido", False)]
        base_filmes = sorted(
            assistidos if len(assistidos) >= 3 else favoritos,
            key=lambda f: (
                f.get("nota_pessoal") is not None,
                f.get("nota_pessoal") if f.get("nota_pessoal") is not None else f.get("vote_average", 0),
            ),
            reverse=True,
        )[:20]

        def _tier_auto(fm):
            nota = fm.get("nota_pessoal")
            if nota is None:
                nota = fm.get("vote_average", 0)
            if nota >= 9.0:
                return "S"
            if nota >= 8.0:
                return "A"
            if nota >= 7.0:
                return "B"
            if nota >= 6.0:
                return "C"
            return "D"

        mapa_tier = {fm.get("id"): _tier_auto(fm) for fm in base_filmes if fm.get("id")}
        lista_ui = ft.ListView(spacing=6)

        def _ciclar_tier(fid):
            atual = mapa_tier.get(fid, "B")
            prox = ordem_letras[(ordem_letras.index(atual) + 1) % len(ordem_letras)]
            mapa_tier[fid] = prox
            _renderizar_lista_tiers()

        def _resetar_auto(ev):
            for fm in base_filmes:
                if fm.get("id"):
                    mapa_tier[fm["id"]] = _tier_auto(fm)
            _renderizar_lista_tiers()

        def _renderizar_lista_tiers():
            controles = []
            for letra, rotulo, _, cor_hex in tiers_meta:
                filmes_t = [f for f in base_filmes if mapa_tier.get(f.get("id")) == letra]
                chips = []
                for fm in filmes_t:
                    fid = fm.get("id")
                    nota = fm.get("nota_pessoal")
                    if nota is None:
                        nota = fm.get("vote_average", 0)
                    chips.append(
                        self._pill_btn(
                            f"[{letra}] {(fm.get('title') or '')[:18]} (★{nota:.1f})",
                            "#1f2937",
                            color=cor_hex,
                            height=28,
                            on_click=lambda e, id_f=fid: _ciclar_tier(id_f),
                        )
                    )
                controles.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, cor_hex),
                        border_radius=8,
                        padding=8,
                        content=ft.Column(
                            tight=True,
                            spacing=4,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(
                                            f"Tier {letra} — {rotulo}",
                                            color=cor_hex,
                                            weight=ft.FontWeight.BOLD,
                                            size=13,
                                            expand=True,
                                        ),
                                        ft.Text(
                                            f"{len(filmes_t)} filme(s) (máx. 4 no card)",
                                            color=COR_TEXTO_FRACO,
                                            size=10,
                                        ),
                                    ],
                                ),
                                ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips)
                                if chips
                                else ft.Text("Nenhum filme neste nível", color=COR_TEXTO_FRACO, size=11, italic=True),
                            ],
                        ),
                    )
                )
            lista_ui.controls = controles
            try:
                self.page.update()
            except Exception:
                pass

        def _gerar_imagem_tier(ev):
            self.page.pop_dialog()
            self._set_status("👑 Gerando sua Tier List 1080×1920...", "#ef4444", carregando=True)

            def _exec():
                try:
                    tiers_final = []
                    for letra, rotulo, cor_rgb, _ in tiers_meta:
                        filmes_t = [f for f in base_filmes if mapa_tier.get(f.get("id")) == letra][:4]
                        itens_com_poster = []
                        for fm in filmes_t:
                            pb = baixar_imagem(fm.get("poster_path"))
                            itens_com_poster.append((fm, pb))
                        tiers_final.append((letra, rotulo, cor_rgb, itens_com_poster))

                    img = gerar_tierlist_png(tiers_final)
                    png_bytes = imagem_png(img)
                    nome_arq = f"tierlist_{datetime.now():%Y%m%d_%H%M}.png"
                    self._set_status("👑 Tier List pronta!", COR_BOTAO)
                    self._exibir_preview_imagem(
                        titulo="👑 Sua Tier List Cinéfila está Pronta!",
                        img_pil=img,
                        png_bytes=png_bytes,
                        nome_arquivo=nome_arq,
                    )
                except Exception as ex:
                    self._tratar_erro(ex, "Não foi possível gerar a Tier List.")

            self.page.run_thread(_exec)

        _renderizar_lista_tiers()
        self._abrir_dialogo(
            ft.Text("👑 Tier List Cinéfila (S / A / B / C / D)", weight=ft.FontWeight.BOLD, color="white", size=15),
            ft.Column(
                tight=True,
                spacing=8,
                controls=[
                    ft.Text(
                        "Toque em qualquer filme para mudar o Tier dele (S → A → B → C → D) antes de gerar a imagem 1080×1920:",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    ft.Container(height=330, content=lista_ui),
                ],
            ),
            acoes=[
                self._pill_btn("🔄 Auto", COR_BORDA, color=COR_TEXTO, height=32, on_click=_resetar_auto),
                self._pill_btn("👑 Gerar Card", "#ef4444", color="white", height=34, on_click=_gerar_imagem_tier),
            ],
            fechar="Cancelar",
        )

    def _abrir_maquina_do_tempo(self):
        cfg = carregar_config_app()
        ano_salvo = str(cfg.get("ano_nascimento", "1999"))
        favoritos = carregar_favoritos()

        c_ano = ft.TextField(
            label="📅 Digite o Ano (ex: seu ano de nascimento)",
            value=ano_salvo,
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            text_size=13,
            dense=True,
        )
        lbl_resumo_local = ft.Text("", color="#4ade80", size=12, weight=ft.FontWeight.BOLD)
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        def _atualizar_resumo_ano(e=None):
            a_str = (c_ano.value or "").strip()
            if len(a_str) == 4 and a_str.isdigit():
                daquele_ano = [f for f in favoritos if (f.get("release_date") or "")[:4] == a_str]
                vistos_ano = [f for f in daquele_ano if f.get("assistido", False)]
                lbl_resumo_local.value = (
                    f"🎬 Na sua lista de {a_str}: {len(daquele_ano)} filme(s) ({len(vistos_ano)} assistido(s))"
                )
            else:
                lbl_resumo_local.value = "Digite um ano com 4 dígitos (ex: 1994, 2001)."
            try:
                self.page.update()
            except Exception:
                pass

        c_ano.on_change = _atualizar_resumo_ano
        _atualizar_resumo_ano()

        def _definir_ano_rapido(ano_int: int):
            c_ano.value = str(ano_int)
            _atualizar_resumo_ano()

        def _viajar_no_tempo(e=None):
            a_str = (c_ano.value or "").strip()
            ano_atual = datetime.now().year
            if not (a_str.isdigit() and 1900 <= int(a_str) <= ano_atual + 2):
                lbl_erro.value = f"Digite um ano válido entre 1900 e {ano_atual + 2}!"
                lbl_erro.visible = True
                self.page.update()
                return

            cfg_novo = carregar_config_app()
            cfg_novo["ano_nascimento"] = int(a_str)
            salvar_config_app(cfg_novo)
            self.page.pop_dialog()

            self.page.navigation_bar.selected_index = 0
            self._atualizar_estilo_streaming("")
            token = self._next_search_token()
            self._set_status(f"🎂 Viajando no tempo para {a_str}...", "#ec4899", carregando=True)

            def _exec():
                try:
                    params = {
                        "primary_release_year": int(a_str),
                        "sort_by": "popularity.desc",
                        "vote_count.gte": 40,
                    }
                    data = _api_get("/discover/movie", params)
                    filmes = _filtrar_filmes(data.get("results", []))
                    if self._search_token == token:
                        self._contexto_raiox = {
                            "nome": f"Lançados em {a_str}",
                            "tipo": "Máquina do Tempo",
                        }
                        self._filtro_raiox = "todos"
                        pag = {
                            "endpoint": "/discover/movie",
                            "params": params,
                            "page": data.get("page", 1),
                            "total_pages": data.get("total_pages", 1),
                            "nota_float": None,
                            "genero_id": None,
                            "label": f"🎂 Máquina do Tempo: {a_str}",
                        }
                        self._on_busca_sucesso(f"🎂 Máquina do Tempo: {a_str}", filmes, paginacao=pag)
                except Exception as ex:
                    self._tratar_erro(ex, f"Erro ao buscar filmes de {a_str}.", token=token)

            self.page.run_thread(_exec)

        anos_atalho = [1985, 1994, 1999, 2001, 2008, 2014, 2019]
        chips_anos = [
            self._pill_btn(
                str(a),
                COR_BG,
                color=COR_DESTAQUE,
                height=28,
                on_click=lambda ev, ano_v=a: _definir_ano_rapido(ano_v),
            )
            for a in anos_atalho
        ]
        chips_anos.append(
            self._pill_btn(
                "🎲 Ano Aleatório",
                "#ec4899",
                color="white",
                height=28,
                on_click=lambda ev: _definir_ano_rapido(random.randint(1975, datetime.now().year - 1)),
            )
        )

        self._abrir_dialogo(
            "🎂 Máquina do Tempo do Cinema",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text(
                        "Descubra os maiores filmes que estrearam no ano em que você nasceu (ou em qualquer ano marcante):",
                        color=COR_TEXTO_FRACO,
                        size=12,
                    ),
                    c_ano,
                    lbl_resumo_local,
                    ft.Text("⚡ Anos lendários do cinema:", color=COR_TEXTO_FRACO, size=11),
                    ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips_anos),
                    lbl_erro,
                ],
            ),
            acoes=[
                self._pill_btn("🎂 Viajar para este Ano", "#ec4899", color="white", height=36, on_click=_viajar_no_tempo),
            ],
            fechar="Cancelar",
        )

    def _abrir_bingo_cinefilo(self):
        favoritos = carregar_favoritos()
        assistidos = [f for f in favoritos if f.get("assistido", False)]

        def _tem_genero(f, nomes_alvo):
            gens = f.get("generos") or [
                _GENEROS_POR_ID[gid] for gid in f.get("genre_ids", []) if gid in _GENEROS_POR_ID
            ]
            return any(g in nomes_alvo for g in gens)

        def _ano_int(f):
            a = (f.get("release_date") or "")[:4]
            return int(a) if a.isdigit() else 0

        ano_corrente = datetime.now().year
        desafios = [
            ("🎞️ Clássico < 1990", "Assistir a um filme lançado antes de 1990", lambda f: 0 < _ano_int(f) < 1990),
            ("📼 Anos 90", "Assistir a um filme lançado nos anos 1990", lambda f: 1990 <= _ano_int(f) <= 1999),
            ("💿 Anos 2000", "Assistir a um filme lançado entre 2000 e 2009", lambda f: 2000 <= _ano_int(f) <= 2009),
            ("🆕 Lançamento", f"Filme de {ano_corrente - 1} ou {ano_corrente}", lambda f: _ano_int(f) >= ano_corrente - 1),
            ("⏳ Épico +2h30", "Filme com 150 minutos ou mais de duração", lambda f: (f.get("duracao") or 0) >= 150),
            ("⚡ Curto < 95m", "Filme rápido com até 95 minutos", lambda f: 0 < (f.get("duracao") or 0) <= 95),
            ("🎨 Animação", "Assistir a um filme de Animação", lambda f: _tem_genero(f, {"Animação"})),
            ("👻 Terror / Susp.", "Assistir a um filme de Terror ou Thriller", lambda f: _tem_genero(f, {"Terror", "Thriller", "Mistério"})),
            ("🚀 Sci-Fi / Fant.", "Filme de Ficção Científica ou Fantasia", lambda f: _tem_genero(f, {"Ficção científica", "Fantasia"})),
            ("😂 Comédia", "Assistir a um filme de Comédia", lambda f: _tem_genero(f, {"Comédia"})),
            ("💥 Ação / Avent.", "Assistir a um filme de Ação ou Aventura", lambda f: _tem_genero(f, {"Ação", "Aventura"})),
            ("🎭 Drama / Rom.", "Assistir a um filme de Drama ou Romance", lambda f: _tem_genero(f, {"Drama", "Romance"})),
            ("🌍 Não-Inglês", "Filme em idioma diferente do inglês (ex: PT, JA, KO, FR)", lambda f: bool(f.get("original_language")) and f.get("original_language") != "en"),
            ("💎 Cult (< 7.0)", "Assistir a um filme com nota TMDB abaixo de 7.0", lambda f: 0 < (f.get("vote_average") or 0) < 7.0),
            ("🌟 Aclamado 8+", "Assistir a um filme com nota TMDB >= 8.0", lambda f: (f.get("vote_average") or 0) >= 8.0),
            ("👑 Nota 9+ Sua", "Dar nota pessoal >= 9.0 para um filme", lambda f: (f.get("nota_pessoal") or 0) >= 9.0),
        ]

        resultados_bingo = []
        for titulo_c, desc_c, fn_check in desafios:
            exemplos = [f for f in assistidos if fn_check(f)]
            resultados_bingo.append((titulo_c, desc_c, bool(exemplos), exemplos))

        # Verifica linhas (4), colunas (4) e diagonais (2)
        linhas_completas = 0
        grade_bool = [r[2] for r in resultados_bingo]
        for r in range(4):
            if all(grade_bool[r * 4 + c] for c in range(4)):
                linhas_completas += 1
        for c in range(4):
            if all(grade_bool[r * 4 + c] for r in range(4)):
                linhas_completas += 1
        if all(grade_bool[i * 5] for i in range(4)):
            linhas_completas += 1
        if all(grade_bool[(i + 1) * 3] for i in range(4)):
            linhas_completas += 1

        marcados = sum(1 for r in grade_bool if r)
        lbl_detalhe_casa = ft.Text(
            "💡 Toque em qualquer casa da cartela para ver a missão e os filmes que a completaram.",
            color=COR_TEXTO_FRACO,
            size=11,
            text_align=ft.TextAlign.CENTER,
        )

        def _inspecionar_casa(idx_c: int):
            tit, desc, ok, exs = resultados_bingo[idx_c]
            if ok:
                nomes = ", ".join((f.get("title") or "")[:24] for f in exs[:3])
                lbl_detalhe_casa.value = f"✅ {tit}: {desc}\n🎬 Concluído com: {nomes}"
                lbl_detalhe_casa.color = "#4ade80"
            else:
                lbl_detalhe_casa.value = f"⭕ {tit}: {desc}\n💡 Dica: marque como '✓ Assistido' um filme que cumpra este desafio!"
                lbl_detalhe_casa.color = "#f0c040"
            try:
                self.page.update()
            except Exception:
                pass

        linhas_grid = []
        for r in range(4):
            celulas = []
            for c in range(4):
                idx = r * 4 + c
                tit, _, ok, exs = resultados_bingo[idx]
                filme_ex = (exs[0].get("title") or "")[:12] if exs else "Pendente"
                celulas.append(
                    ft.Container(
                        expand=True,
                        height=68,
                        bgcolor="#064e3b" if ok else COR_BG,
                        border=ft.Border.all(1.5 if ok else 1, "#4ade80" if ok else COR_BORDA),
                        border_radius=8,
                        padding=4,
                        ink=True,
                        on_click=lambda ev, i=idx: _inspecionar_casa(i),
                        alignment=ft.Alignment.CENTER,
                        content=ft.Column(
                            tight=True,
                            spacing=2,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Text(
                                    tit,
                                    color="white" if ok else COR_TEXTO_FRACO,
                                    weight=ft.FontWeight.BOLD,
                                    size=10,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                    text_align=ft.TextAlign.CENTER,
                                ),
                                ft.Text(
                                    f"✅ {filme_ex}" if ok else "⭕ Falta",
                                    color="#4ade80" if ok else COR_TEXTO_FRACO,
                                    size=9,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                    text_align=ft.TextAlign.CENTER,
                                ),
                            ],
                        ),
                    )
                )
            linhas_grid.append(ft.Row(spacing=5, controls=celulas))

        async def _copiar_bingo_zap(ev):
            grade_emojis = []
            for r in range(4):
                grade_emojis.append(" ".join("✅" if grade_bool[r * 4 + c] else "⬜" for c in range(4)))
            txt = (
                f"🎰 *MEU BINGO CINÉFILO ({marcados}/16)*\n"
                f"🏆 Bingos (Linhas/Colunas/Diagonais): *{linhas_completas}*\n\n"
                + "\n".join(grade_emojis)
            )
            try:
                await self.clipboard.set(txt)
                self._notificar("📋 Cartela do Bingo copiada pro WhatsApp!", COR_BOTAO)
            except Exception:
                try:
                    await self.share.share_text(txt, title="Meu Bingo Cinéfilo")
                except Exception:
                    pass

        status_bingo = (
            f"🎉 BINGO! {linhas_completas} linha(s)/coluna(s) completa(s)! ({marcados}/16 casas)"
            if linhas_completas > 0
            else f"🎯 Progresso: {marcados}/16 casas marcadas — Complete uma fileira de 4 para fazer BINGO!"
        )

        self._abrir_dialogo(
            "🎰 Bingo Cinéfilo 4×4",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=6,
                controls=[
                    ft.Text(
                        status_bingo,
                        color="#4ade80" if linhas_completas > 0 else "#f0c040",
                        weight=ft.FontWeight.BOLD,
                        size=12,
                    ),
                    *linhas_grid,
                    ft.Container(
                        bgcolor="#111827",
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=8,
                        content=lbl_detalhe_casa,
                    ),
                ],
            ),
            acoes=[
                self._pill_btn("📋 Copiar Cartela", "#d946ef", color="white", height=34, on_click=_copiar_bingo_zap),
            ],
        )

    def _abrir_calculadora_economia(self):
        favoritos = carregar_favoritos()
        assistidos = [f for f in favoritos if f.get("assistido", False)]
        cfg = carregar_config_app()

        c_ingresso = ft.TextField(
            label="🎟️ Ingresso (R$)",
            value=str(cfg.get("preco_ingresso", "35.00")),
            width=125,
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            dense=True,
        )
        c_pipoca = ft.TextField(
            label="🍿 Combo Pipoca (R$)",
            value=str(cfg.get("preco_pipoca", "40.00")),
            width=145,
            keyboard_type=ft.KeyboardType.NUMBER,
            bgcolor=COR_BG,
            color="white",
            text_size=12,
            dense=True,
        )

        area_resultados = ft.Column(tight=True, spacing=8)
        estado_resumo = {"zap": ""}

        def _recalcular(e=None):
            try:
                v_ing = float((c_ingresso.value or "35").replace(",", "."))
            except ValueError:
                v_ing = 35.0
            try:
                v_pip = float((c_pipoca.value or "40").replace(",", "."))
            except ValueError:
                v_pip = 40.0

            cfg_at = carregar_config_app()
            cfg_at["preco_ingresso"] = v_ing
            cfg_at["preco_pipoca"] = v_pip
            salvar_config_app(cfg_at)

            qtd = len(assistidos)
            minutos = sum(f.get("duracao") or 115 for f in assistidos)
            horas = max(1.0, minutos / 60.0) if qtd > 0 else 0.0

            total_ingressos = qtd * v_ing
            total_pipoca = qtd * v_pip
            total_experiencia = total_ingressos + total_pipoca
            baldes_pipoca = round(qtd * 2.5, 1)

            ano_atual = str(datetime.now().year)
            qtd_ano = sum(
                1
                for f in assistidos
                if (f.get("assistido_em") or f.get("adicionado_em") or "").startswith(ano_atual)
            )
            economia_ano = qtd_ano * (v_ing + v_pip)

            estado_resumo["zap"] = (
                f"💰 *MEU EXTRATO CINÉFILO*\n"
                f"🎬 Filmes assistidos: *{qtd}* ({minutos // 60}h de tela)\n"
                f"🎟️ Valor em Ingressos: *R$ {total_ingressos:,.2f}*\n"
                f"🍿 Valor com Pipoca/Combo: *R$ {total_experiencia:,.2f}*\n"
                f"📅 Só em {ano_atual}: *R$ {economia_ano:,.2f}* ({qtd_ano} filmes)\n"
                f"🪣 Equivalente a ~{baldes_pipoca:.0f} litros de pipoca!"
            ).replace(",", "X").replace(".", ",").replace("X", ".")

            area_resultados.controls = [
                ft.Container(
                    bgcolor="#064e3b",
                    border=ft.Border.all(1, "#4ade80"),
                    border_radius=10,
                    padding=12,
                    content=ft.Column(
                        tight=True,
                        spacing=4,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text("💎 VALOR TOTAL EM EXPERIÊNCIA DE CINEMA", color="#a7f3d0", size=11, weight=ft.FontWeight.BOLD),
                            ft.Text(
                                f"R$ {total_experiencia:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                                color="white",
                                size=24,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.Text(
                                f"Baseado nos seus {qtd} filme(s) assistido(s) ({minutos // 60}h {minutos % 60:02d}m)",
                                color="#d1fae5",
                                size=11,
                            ),
                        ],
                    ),
                ),
                ft.Row(
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[
                        ft.Container(
                            bgcolor=COR_BG,
                            border=ft.Border.all(1, COR_BORDA),
                            border_radius=8,
                            padding=8,
                            width=130,
                            content=ft.Column(
                                tight=True,
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Text(
                                        f"R$ {total_ingressos:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                                        color=COR_DESTAQUE,
                                        weight=ft.FontWeight.BOLD,
                                        size=14,
                                    ),
                                    ft.Text("Só em Ingressos", color=COR_TEXTO_FRACO, size=10),
                                ],
                            ),
                        ),
                        ft.Container(
                            bgcolor=COR_BG,
                            border=ft.Border.all(1, COR_BORDA),
                            border_radius=8,
                            padding=8,
                            width=130,
                            content=ft.Column(
                                tight=True,
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Text(
                                        f"R$ {total_pipoca:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                                        color="#f0c040",
                                        weight=ft.FontWeight.BOLD,
                                        size=14,
                                    ),
                                    ft.Text("Só em Pipoca/Combo", color=COR_TEXTO_FRACO, size=10),
                                ],
                            ),
                        ),
                    ],
                ),
                ft.Container(
                    bgcolor="#111827",
                    border=ft.Border.all(1, COR_BORDA),
                    border_radius=8,
                    padding=10,
                    content=ft.Column(
                        tight=True,
                        spacing=4,
                        controls=[
                            ft.Text(
                                f"📅 Em {ano_atual}: R$ {economia_ano:,.2f} em {qtd_ano} sessão(ões)".replace(",", "X").replace(".", ",").replace("X", "."),
                                color="#4ade80",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.Text(
                                f"🍿 Pipoca imaginária consumida: ~{baldes_pipoca:.0f} litros ({qtd} baldes grandes)",
                                color=COR_TEXTO,
                                size=12,
                            ),
                            ft.Text(
                                f"⏱️ Valor por hora de diversão: R$ {(total_experiencia / horas if horas else 0):.2f}/hora".replace(".", ","),
                                color=COR_TEXTO_FRACO,
                                size=11,
                            ),
                        ],
                    ),
                ),
            ]
            try:
                self.page.update()
            except Exception:
                pass

        c_ingresso.on_change = _recalcular
        c_pipoca.on_change = _recalcular
        _recalcular()

        async def _copiar_extrato(ev):
            txt = estado_resumo.get("zap", "")
            if not txt:
                return
            try:
                await self.clipboard.set(txt)
                self._notificar("📋 Extrato Cinéfilo copiado pro WhatsApp!", COR_BOTAO)
            except Exception:
                try:
                    await self.share.share_text(txt, title="Meu Extrato Cinéfilo")
                except Exception:
                    pass

        self._abrir_dialogo(
            "💰 Calculadora Cinema & Pipoca",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text(
                        "Personalize os preços médios da sua cidade para ver quanto vale sua maratona de filmes:",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    ft.Row(spacing=8, controls=[c_ingresso, c_pipoca]),
                    area_resultados,
                ],
            ),
            acoes=[
                self._pill_btn("📋 Copiar Extrato", "#16a34a", color="white", height=34, on_click=_copiar_extrato),
            ],
        )

    def _abrir_conexao_dupla(self):
        c_p1 = ft.TextField(
            label="🎭 Pessoa 1 (Ator / Diretor)",
            hint_text="Ex: Leonardo DiCaprio",
            bgcolor=COR_BG,
            color="white",
            text_size=13,
            dense=True,
        )
        c_p2 = ft.TextField(
            label="🎬 Pessoa 2 (Ator / Diretor)",
            hint_text="Ex: Martin Scorsese",
            bgcolor=COR_BG,
            color="white",
            text_size=13,
            dense=True,
        )
        lbl_erro = ft.Text("", color=COR_FAVORITO, size=12, visible=False)

        duplas_famosas = [
            ("DiCaprio + Scorsese", "Leonardo DiCaprio", "Martin Scorsese"),
            ("Gosling + Emma Stone", "Ryan Gosling", "Emma Stone"),
            ("De Niro + Al Pacino", "Robert De Niro", "Al Pacino"),
            ("Cillian + Nolan", "Cillian Murphy", "Christopher Nolan"),
            ("Samuel L. + Tarantino", "Samuel L. Jackson", "Quentin Tarantino"),
            ("Adam Sandler + Drew", "Adam Sandler", "Drew Barrymore"),
        ]

        def _preencher_dupla(n1: str, n2: str):
            c_p1.value = n1
            c_p2.value = n2
            lbl_erro.visible = False
            try:
                self.page.update()
            except Exception:
                pass

        def _executar_conexao(ev=None):
            n1 = (c_p1.value or "").strip()
            n2 = (c_p2.value or "").strip()
            if not n1 or not n2:
                lbl_erro.value = "Digite o nome das 2 pessoas para buscar os filmes em comum!"
                lbl_erro.visible = True
                self.page.update()
                return

            self.page.pop_dialog()
            self.page.navigation_bar.selected_index = 0
            self._atualizar_estilo_streaming("")
            token = self._next_search_token()
            self._set_status(f"🎭 Buscando parceria: {n1} & {n2}...", "#8b5cf6", carregando=True)

            def _exec():
                try:
                    nome_r1, nome_r2, filmes_comuns = buscar_conexao_dupla(n1, n2)
                    if self._search_token != token:
                        return
                    if not nome_r1 or not nome_r2:
                        self._notificar("Não foi possível encontrar uma das pessoas no TMDB.", COR_FAVORITO)
                        return
                    titulo_par = f"🎭 {nome_r1} & {nome_r2}"
                    self._contexto_raiox = {
                        "nome": f"{nome_r1} + {nome_r2}",
                        "tipo": "Parceria / Conexão Dupla",
                    }
                    self._filtro_raiox = "todos"
                    self._on_busca_sucesso(titulo_par, filmes_comuns, paginacao=None)
                except Exception as ex:
                    self._tratar_erro(ex, "Erro ao buscar filmes em comum da dupla.", token=token)

            self.page.run_thread(_exec)

        chips_duplas = [
            self._pill_btn(
                rot,
                COR_BG,
                color=COR_DESTAQUE,
                height=28,
                on_click=lambda e, a=p1, b=p2: _preencher_dupla(a, b),
            )
            for rot, p1, p2 in duplas_famosas
        ]

        self._abrir_dialogo(
            "🎭 Conexão Dupla (Em Comum)",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text(
                        "Descubra todos os filmes em que 2 atores ou diretores trabalharam juntos:",
                        color=COR_TEXTO_FRACO,
                        size=12,
                    ),
                    c_p1,
                    c_p2,
                    ft.Text("⚡ Duplas icônicas (toque para preencher):", color=COR_TEXTO_FRACO, size=11),
                    ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips_duplas),
                    lbl_erro,
                ],
            ),
            acoes=[
                self._pill_btn("🔍 Buscar Filmes Juntos", "#8b5cf6", color="white", height=36, on_click=_executar_conexao),
            ],
            fechar="Cancelar",
        )

    async def _escolher_json(self, titulo: str):
        """Abre o seletor de arquivos e devolve o JSON lido (None se o usuário cancelar)."""
        arquivos = await self.file_picker.pick_files(dialog_title=titulo, allowed_extensions=["json"], with_data=True)
        if not arquivos:
            return None
        arq = arquivos[0]
        if arq.bytes:
            return json.loads(arq.bytes.decode("utf-8"))
        if arq.path:
            return json.loads(Path(arq.path).read_text(encoding="utf-8"))
        return None

    async def _comparar_com_amigo(self, e=None):
        meus = carregar_favoritos()
        if not meus:
            self._notificar("Adicione alguns filmes à sua lista antes de comparar!", COR_FAVORITO)
            return

        try:
            lido = await self._escolher_json("Selecione o arquivo JSON exportado pelo seu amigo")
            if lido is None:
                return
            dados_amigo = extrair_filmes_backup(lido)
            if dados_amigo is None:
                raise ValueError("Formato inválido.")
        except Exception as ex:
            self._notificar(f"Arquivo JSON inválido: {ex}", COR_FAVORITO)
            return

        mapa_meu = {f.get("id"): f for f in meus if isinstance(f, dict) and f.get("id")}
        mapa_amigo = {f.get("id"): f for f in dados_amigo if isinstance(f, dict) and f.get("id")}
        ids_comuns = [fid for fid in mapa_meu if fid in mapa_amigo]

        para_ver_juntos = [
            mapa_meu[fid]
            for fid in ids_comuns
            if not mapa_meu[fid].get("assistido") or not mapa_amigo[fid].get("assistido")
        ]
        comparar_notas = [
            (mapa_meu[fid], mapa_amigo[fid])
            for fid in ids_comuns
            if mapa_meu[fid].get("nota_pessoal") is not None or mapa_amigo[fid].get("nota_pessoal") is not None
        ]
        indicacoes_amigo = sorted(
            [
                f
                for fid, f in mapa_amigo.items()
                if fid not in mapa_meu and (f.get("nota_pessoal") or f.get("vote_average", 0)) >= 7.0
            ],
            key=lambda f: (f.get("nota_pessoal") or 0, f.get("vote_average", 0)),
            reverse=True,
        )[:10]

        def _abrir_filme_match(f):
            self.page.pop_dialog()
            self._carregar_detalhes(f)

        itens_lista = [
            ft.Text(
                f"{len(ids_comuns)} em comum • {len(para_ver_juntos)} para ver juntos • {len(indicacoes_amigo)} indicações",
                color=COR_DESTAQUE,
                weight=ft.FontWeight.BOLD,
                size=12,
            ),
            ft.Text("🍿 Para Assistir Juntos (Match!)", color="white", weight=ft.FontWeight.BOLD, size=14),
        ]

        if para_ver_juntos:
            for fm in para_ver_juntos:
                fid = fm["id"]
                sm = "✓ Você viu" if mapa_meu[fid].get("assistido") else "○ Você quer ver"
                sa = "✓ Amigo viu" if mapa_amigo[fid].get("assistido") else "○ Amigo quer ver"
                itens_lista.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=10,
                        ink=True,
                        on_click=lambda ev, f=fm: _abrir_filme_match(f),
                        content=ft.Column(
                            spacing=3,
                            horizontal_alignment=ft.CrossAxisAlignment.START,
                            controls=[
                                ft.Text(fm.get("title", ""), color="white", weight=ft.FontWeight.BOLD, size=13),
                                ft.Text(f"{sm} • {sa}", color="#4ade80", size=11),
                            ],
                        ),
                    )
                )
        else:
            itens_lista.append(ft.Text("Nenhum filme pendente em comum.", color=COR_TEXTO_FRACO, italic=True, size=12))

        itens_lista.append(ft.Text("⚖️ Comparativo de Notas", color="white", weight=ft.FontWeight.BOLD, size=14))
        if comparar_notas:
            for fm_m, fm_a in comparar_notas:
                nm = fm_m.get("nota_pessoal")
                na = fm_a.get("nota_pessoal")
                sm = f"⭐ {nm:.1f}" if nm is not None else "Sem nota"
                sa = f"⭐ {na:.1f}" if na is not None else "Sem nota"
                itens_lista.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=10,
                        ink=True,
                        on_click=lambda ev, f=fm_m: _abrir_filme_match(f),
                        content=ft.Column(
                            spacing=3,
                            horizontal_alignment=ft.CrossAxisAlignment.START,
                            controls=[
                                ft.Text(fm_m.get("title", ""), color="white", weight=ft.FontWeight.BOLD, size=13),
                                ft.Text(f"Você: {sm} × Amigo: {sa}", color=COR_NOTA_PESSOAL, size=11),
                            ],
                        ),
                    )
                )
        else:
            itens_lista.append(
                ft.Text("Vocês ainda não avaliaram os mesmos filmes.", color=COR_TEXTO_FRACO, italic=True, size=12)
            )

        itens_lista.append(ft.Text("💡 Indicações do Amigo pra Você", color="white", weight=ft.FontWeight.BOLD, size=14))
        if indicacoes_amigo:
            for fm_a in indicacoes_amigo:
                nota_exib = fm_a.get("nota_pessoal")
                txt_nota = (
                    f"Amigo: ⭐ {nota_exib:.1f}"
                    if nota_exib is not None
                    else f"TMDB: ⭐ {fm_a.get('vote_average', 0):.1f}"
                )
                itens_lista.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=10,
                        ink=True,
                        on_click=lambda ev, f=fm_a: _abrir_filme_match(f),
                        content=ft.Column(
                            spacing=3,
                            horizontal_alignment=ft.CrossAxisAlignment.START,
                            controls=[
                                ft.Text(fm_a.get("title", ""), color="white", weight=ft.FontWeight.BOLD, size=13),
                                ft.Text(txt_nota, color=COR_DESTAQUE, size=11),
                            ],
                        ),
                    )
                )
        else:
            itens_lista.append(ft.Text("Nenhuma indicação nova encontrada.", color=COR_TEXTO_FRACO, italic=True, size=12))

        self._abrir_dialogo(
            "🤝 Match de Filmes com Amigo",
            ft.Container(
                height=360,
                content=ft.ListView(spacing=8, controls=itens_lista),
            ),
        )

    @staticmethod
    def _card_metrica(valor: str, rotulo: str, cor: str):
        return ft.Container(
            bgcolor=COR_BG,
            border=ft.Border.all(1, COR_BORDA),
            border_radius=8,
            padding=8,
            width=122,
            content=ft.Column(
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=2,
                controls=[
                    ft.Text(valor, color=cor, size=16, weight=ft.FontWeight.BOLD),
                    ft.Text(rotulo, color=COR_TEXTO_FRACO, size=10, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ],
            ),
        )

    def _mostrar_estatisticas(self):
        favoritos = carregar_favoritos()
        rs = resumo_series()
        if not favoritos and not rs["total"]:
            self._notificar("Adicione filmes ou séries para ver estatísticas!", COR_FAVORITO)
            return

        assistidos = [f for f in favoritos if f.get("assistido", False)]
        nao_assistidos = [f for f in favoritos if not f.get("assistido", False)]

        genero_count = {}
        decada_count = {}
        favoritos_atualizados = False
        for filme in assistidos:
            generos = filme.get("generos") or [
                _GENEROS_POR_ID[gid] for gid in filme.get("genre_ids", []) if gid in _GENEROS_POR_ID
            ]
            if generos and not filme.get("generos"):
                filme["generos"] = generos
                favoritos_atualizados = True
            for g in generos:
                genero_count[g] = genero_count.get(g, 0) + 1
            ano_str = (filme.get("release_date") or "")[:4]
            if ano_str.isdigit():
                dec = f"Anos {(int(ano_str) // 10) * 10}"
                decada_count[dec] = decada_count.get(dec, 0) + 1

        if favoritos_atualizados:
            salvar_favoritos(favoritos)

        notas_tmdb = [f.get("vote_average", 0) for f in assistidos if f.get("vote_average")]
        notas_pessoais = [f.get("nota_pessoal") for f in assistidos if f.get("nota_pessoal") is not None]
        media_tmdb = sum(notas_tmdb) / len(notas_tmdb) if notas_tmdb else 0
        media_pessoal = sum(notas_pessoais) / len(notas_pessoais) if notas_pessoais else 0

        minutos_totais = sum(f.get("duracao") or 115 for f in assistidos)
        horas, mins = divmod(minutos_totais, 60)
        rotulo_tempo = f"Horas ({minutos_totais / 1440:.1f}d)" if minutos_totais >= 1440 else "Horas de Tela"
        valor_tempo = f"{horas}h {mins:02d}m" if assistidos else "0h"

        cards_metricas = [
            self._card_metrica(valor, rotulo, cor)
            for rotulo, valor, cor in [
                ("Total", str(len(favoritos)), COR_DESTAQUE),
                ("Assistidos", str(len(assistidos)), COR_ASSISTIDO),
                ("Quero Ver", str(len(nao_assistidos)), COR_FAVORITO),
                ("Média TMDB", f"{media_tmdb:.1f}", "#f0c040"),
                ("Sua Média", f"{media_pessoal:.1f}" if notas_pessoais else "—", COR_NOTA_PESSOAL),
                (rotulo_tempo, valor_tempo, "#a855f7"),
            ]
        ]

        conteudo_stats = [
            ft.Text("🎬 Filmes", color="white", weight=ft.FontWeight.BOLD, size=14),
            ft.Row(
                wrap=True,
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8,
                run_spacing=8,
                controls=cards_metricas,
            ),
        ]

        if rs["total"]:
            h_series = rs["minutos"] // 60
            conteudo_stats.append(ft.Text("📺 Séries", color="white", weight=ft.FontWeight.BOLD, size=14))
            conteudo_stats.append(
                ft.Row(
                    wrap=True,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=8,
                    run_spacing=8,
                    controls=[
                        self._card_metrica(str(rs["total"]), "Séries", COR_DESTAQUE),
                        self._card_metrica(str(rs["episodios"]), "Episódios", COR_ASSISTIDO),
                        self._card_metrica(f"{h_series}h", "Horas em Séries", "#a855f7"),
                        self._card_metrica(str(rs["concluidas"]), "Concluídas", "#f0c040"),
                    ],
                )
            )
            for (serie, eps), medalha in zip(rs["ranking"][:3], ("🥇", "🥈", "🥉")):
                conteudo_stats.append(
                    ft.Text(f"{medalha} {serie.get('name', 'Série')}: {eps} episódio(s)", color=COR_TEXTO, size=12)
                )
            total_h = (minutos_totais + rs["minutos"]) // 60
            conteudo_stats.append(
                ft.Text(
                    f"⏱️ Tempo total de tela: {total_h}h ({total_h / 24:.1f} dias) somando filmes e séries",
                    color=COR_TEXTO_FRACO,
                    size=12,
                    weight=ft.FontWeight.BOLD,
                )
            )

        if decada_count:
            top_decadas = sorted(decada_count.items(), key=lambda x: x[1], reverse=True)[:4]
            txt_dec = "  •  ".join(f"{d}: {c}" for d, c in top_decadas)
            conteudo_stats.append(
                ft.Text(f"🕰️ Décadas mais assistidas:  {txt_dec}", color=COR_TEXTO_FRACO, size=12, weight=ft.FontWeight.BOLD)
            )

        if genero_count:
            conteudo_stats.append(ft.Text("🎭 Gêneros Assistidos", color="white", weight=ft.FontWeight.BOLD, size=14))
            generos_ordenados = sorted(genero_count.items(), key=lambda x: x[1], reverse=True)[:8]
            total_oc = sum(c for _, c in generos_ordenados)
            cores = ["#58a6ff", "#238636", "#f85149", "#f0c040", "#a855f7", "#06b6d4", "#ec4899", "#14b8a6"]
            for idx, (gen, cnt) in enumerate(generos_ordenados):
                pct = (cnt / total_oc) * 100
                cor = cores[idx % len(cores)]
                conteudo_stats.append(
                    ft.Column(
                        spacing=2,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text(gen, color=COR_TEXTO, size=12, weight=ft.FontWeight.BOLD),
                                    ft.Text(f"{cnt} ({pct:.0f}%)", color=COR_TEXTO_FRACO, size=12),
                                ],
                            ),
                            ft.ProgressBar(value=cnt / total_oc, color=cor, bgcolor=COR_BG, bar_height=8),
                        ],
                    )
                )
        else:
            conteudo_stats.append(
                ft.Text("Marque filmes como assistidos para ver o gráfico de gêneros.", color=COR_TEXTO_FRACO, size=12)
            )

        def _ir_conquistas(ev):
            self.page.pop_dialog()
            self._abrir_conquistas()

        def _ir_cinema(ev):
            self.page.pop_dialog()
            self._abrir_cinema_do_ano()

        self._abrir_dialogo(
            "📊 Suas Estatísticas",
            ft.Container(
                height=360,
                content=ft.ListView(spacing=10, controls=conteudo_stats),
            ),
            acoes=[
                self._pill_btn("🎦 Cinema", "#be123c", height=32, on_click=_ir_cinema),
                self._pill_btn("🏅 Conquistas", "#eab308", color="#111111", height=32, on_click=_ir_conquistas),
            ],
        )

    def _abrir_conquistas(self):
        favoritos = carregar_favoritos()
        assistidos = [f for f in favoritos if f.get("assistido", False)]
        rs = resumo_series()
        minutos_totais = sum(f.get("duracao") or 115 for f in assistidos) + rs["minutos"]
        horas_totais = minutos_totais // 60

        avaliados = [f for f in favoritos if f.get("nota_pessoal") is not None]
        obras_primas = [f for f in avaliados if (f.get("nota_pessoal") or 0) >= 9.5]
        comentados = [f for f in favoritos if (f.get("comentario_pessoal") or "").strip()]
        etiquetas_unicas = {t for f in favoritos for t in (f.get("etiquetas") or []) if t}

        generos_vistos = set()
        decadas_vistas = set()
        for f in assistidos:
            gens = f.get("generos") or [
                _GENEROS_POR_ID[gid] for gid in f.get("genre_ids", []) if gid in _GENEROS_POR_ID
            ]
            for g in gens:
                if g:
                    generos_vistos.add(g)
            ano_s = (f.get("release_date") or "")[:4]
            if ano_s.isdigit():
                decadas_vistas.add((int(ano_s) // 10) * 10)

        medalhas_def = [
            ("🍿", "Primeira Sessão", "Marcar seu 1º filme como assistido", len(assistidos), 1),
            ("🎬", "Cinéfilo em Ritmo", "Assistir a 10 filmes", len(assistidos), 10),
            ("🏆", "Mestre das Telas", "Assistir a 50 filmes", len(assistidos), 50),
            ("👑", "Lenda do Cinema", "Assistir a 100 filmes", len(assistidos), 100),
            ("⏱️", "Maratonista", "Acumular 24 horas de tela (filmes + séries)", horas_totais, 24),
            ("⏳", "Senhor do Tempo", "Acumular 100 horas de tela (filmes + séries)", horas_totais, 100),
            ("⭐", "Juiz de Cinema", "Dar nota pessoal para 5 filmes", len(avaliados), 5),
            ("📝", "Crítico Oficial", "Escrever 5 reviews/comentários", len(comentados), 5),
            ("🏷️", "Curador de Listas", "Criar 3 etiquetas diferentes", len(etiquetas_unicas), 3),
            ("🌈", "Explorador de Gêneros", "Assistir a 6 gêneros diferentes", len(generos_vistos), 6),
            ("🕰️", "Viajante do Tempo", "Assistir a filmes de 4 décadas", len(decadas_vistas), 4),
            ("💎", "Caçador de Obras-Primas", "Dar nota 9.5 ou 10 para um filme", len(obras_primas), 1),
            ("📺", "Primeiro Episódio", "Marcar 1 episódio de série como visto", rs["episodios"], 1),
            ("🛋️", "Maratonista de Séries", "Ver 100 episódios", rs["episodios"], 100),
            ("🏁", "Até o Último Episódio", "Concluir uma série inteira", rs["concluidas"], 1),
            ("📡", "Em Dia com Tudo", "Acompanhar 5 séries", rs["total"], 5),
        ]

        desbloqueadas = sum(1 for _, _, _, atual, meta in medalhas_def if atual >= meta)
        total_med = len(medalhas_def)

        if desbloqueadas >= 13:
            nivel_titulo = "👑 Nível 5: Lenda da Sétima Arte"
            cor_nivel = "#f0c040"
        elif desbloqueadas >= 9:
            nivel_titulo = "🏆 Nível 4: Crítico de Elite"
            cor_nivel = "#a855f7"
        elif desbloqueadas >= 5:
            nivel_titulo = "🎬 Nível 3: Cinéfilo Dedicado"
            cor_nivel = "#4ade80"
        elif desbloqueadas >= 2:
            nivel_titulo = "🍿 Nível 2: Fã de Cinema"
            cor_nivel = COR_DESTAQUE
        else:
            nivel_titulo = "🎟️ Nível 1: Pipoqueiro Casual"
            cor_nivel = COR_TEXTO

        itens_conquistas = [
            ft.Container(
                bgcolor="#111827",
                border=ft.Border.all(1, cor_nivel),
                border_radius=10,
                padding=10,
                content=ft.Column(
                    tight=True,
                    spacing=5,
                    controls=[
                        ft.Text(nivel_titulo, color=cor_nivel, weight=ft.FontWeight.BOLD, size=14),
                        ft.Text(
                            f"🏅 {desbloqueadas} de {total_med} conquistas desbloqueadas ({desbloqueadas / total_med * 100:.0f}%)",
                            color="white",
                            size=12,
                        ),
                        ft.ProgressBar(
                            value=desbloqueadas / total_med,
                            color=cor_nivel,
                            bgcolor=COR_BG,
                            bar_height=8,
                        ),
                    ],
                ),
            )
        ]

        for icone, nome, desc, atual, meta in medalhas_def:
            ok = atual >= meta
            progresso = min(1.0, atual / max(meta, 1))
            itens_conquistas.append(
                ft.Container(
                    bgcolor="#10261a" if ok else COR_BG,
                    border=ft.Border.all(1, "#238636" if ok else COR_BORDA),
                    border_radius=8,
                    padding=9,
                    content=ft.Column(
                        tight=True,
                        spacing=4,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Text(
                                        f"{icone} {nome}",
                                        color="#4ade80" if ok else "white",
                                        weight=ft.FontWeight.BOLD,
                                        size=13,
                                        expand=True,
                                    ),
                                    ft.Text(
                                        "✓ CONCLUÍDO" if ok else f"{atual}/{meta}",
                                        color="#f0c040" if ok else COR_TEXTO_FRACO,
                                        weight=ft.FontWeight.BOLD,
                                        size=11,
                                    ),
                                ],
                            ),
                            ft.Text(desc, color=COR_TEXTO_FRACO, size=11),
                            ft.ProgressBar(
                                value=progresso,
                                color="#4ade80" if ok else COR_DESTAQUE,
                                bgcolor=COR_CARD,
                                bar_height=5,
                            ),
                        ],
                    ),
                )
            )

        self._abrir_dialogo(
            "🏅 Conquistas de Cinéfilo",
            ft.Container(
                height=380,
                content=ft.ListView(spacing=8, controls=itens_conquistas),
            ),
        )

    def _abrir_diario(self):
        favoritos = carregar_favoritos()
        assistidos = [f for f in favoritos if f.get("assistido", False)]
        if not assistidos:
            self._notificar("Marque alguns filmes como '✓ Assistido' para montar seu Diário!", COR_FAVORITO)
            return

        meses_nomes = {
            1: "Janeiro",
            2: "Fevereiro",
            3: "Março",
            4: "Abril",
            5: "Maio",
            6: "Junho",
            7: "Julho",
            8: "Agosto",
            9: "Setembro",
            10: "Outubro",
            11: "Novembro",
            12: "Dezembro",
        }

        lista_timeline = ft.ListView(spacing=8)

        def _parse_data_filme(f):
            raw = (f.get("assistido_em") or f.get("adicionado_em") or "").strip()
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y"):
                try:
                    return datetime.strptime(raw[:16] if " " in raw else raw[:10], fmt)
                except ValueError:
                    pass
            return None

        def _abrir_editar_data(filme_alvo):
            dt_atual = _parse_data_filme(filme_alvo) or datetime.now()
            c_data = ft.TextField(
                label="Data da sessão (dd/mm/aaaa)",
                value=dt_atual.strftime("%d/%m/%Y"),
                bgcolor=COR_BG,
                color="white",
                dense=True,
            )
            lbl_err = ft.Text("", color=COR_FAVORITO, size=11, visible=False)

            def _salvar_data(ev):
                txt = (c_data.value or "").strip()
                try:
                    nova_dt = datetime.strptime(txt, "%d/%m/%Y")
                except ValueError:
                    lbl_err.value = "Formato inválido! Use dd/mm/aaaa."
                    lbl_err.visible = True
                    self.page.update()
                    return
                atualizar_favorito(
                    filme_alvo.get("id"),
                    filme_alvo,
                    assistido=True,
                    assistido_em=nova_dt.strftime("%Y-%m-%d 20:00"),
                )
                self.page.pop_dialog()
                self._atualizar_lista_favoritos()
                self._abrir_diario()

            self._abrir_dialogo(
                "📅 Data da Sessão",
                ft.Column(
                    tight=True,
                    spacing=8,
                    controls=[
                        ft.Text(
                            filme_alvo.get("title", ""),
                            color=COR_DESTAQUE,
                            weight=ft.FontWeight.BOLD,
                            size=13,
                        ),
                        c_data,
                        lbl_err,
                    ],
                ),
                acoes=[
                    self._pill_btn("Salvar", COR_BOTAO, color="white", height=34, on_click=_salvar_data),
                ],
                fechar="Cancelar",
            )

        def _ir_filme(f):
            self.page.pop_dialog()
            self._carregar_detalhes(f, de_favoritos=True)

        # Agrupar por Ano/Mês
        com_datas = []
        for f in assistidos:
            dt = _parse_data_filme(f)
            chave_ord = dt.strftime("%Y-%m-%d %H:%M") if dt else "0000-00-00"
            com_datas.append((chave_ord, dt, f))
        com_datas.sort(key=lambda x: x[0], reverse=True)

        grupos = {}
        ordem_grupos = []
        for _, dt, f in com_datas:
            if dt:
                chave_g = f"🗓️ {meses_nomes[dt.month]} de {dt.year}"
            else:
                chave_g = "🗓️ Datas anteriores (sem data exata)"
            if chave_g not in grupos:
                grupos[chave_g] = []
                ordem_grupos.append(chave_g)
            grupos[chave_g].append((dt, f))

        controles_tl = []
        for chave_g in ordem_grupos:
            itens_g = grupos[chave_g]
            mins_g = sum(x[1].get("duracao") or 115 for x in itens_g)
            controles_tl.append(
                ft.Container(
                    bgcolor="#1f2937",
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(
                                chave_g,
                                color=COR_DESTAQUE,
                                weight=ft.FontWeight.BOLD,
                                size=12,
                                expand=True,
                            ),
                            ft.Text(
                                f"{len(itens_g)} filme(s) • {mins_g // 60}h{mins_g % 60:02d}m",
                                color=COR_TEXTO_FRACO,
                                size=11,
                            ),
                        ],
                    ),
                )
            )
            for dt, fm in itens_g:
                str_dia = dt.strftime("%d/%m/%Y") if dt else "Sem data"
                ano_lanc = (fm.get("release_date") or "")[:4] or "—"
                nota_p = fm.get("nota_pessoal")
                str_nota = f"⭐ {nota_p:.1f}" if nota_p is not None else f"★ {fm.get('vote_average', 0):.1f}"
                controles_tl.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=9,
                        content=ft.Column(
                            tight=True,
                            spacing=5,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Text(
                                            f"{fm.get('title', '')} ({ano_lanc})",
                                            color="white",
                                            weight=ft.FontWeight.BOLD,
                                            size=13,
                                            expand=True,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                        ),
                                        ft.Text(
                                            str_nota,
                                            color=COR_NOTA_PESSOAL,
                                            weight=ft.FontWeight.BOLD,
                                            size=12,
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    wrap=True,
                                    run_spacing=4,
                                    controls=[
                                        ft.Text(f"📍 Visto em: {str_dia}", color="#4ade80", size=11),
                                        ft.Row(
                                            spacing=6,
                                            controls=[
                                                self._pill_btn(
                                                    "📅 Data",
                                                    COR_BORDA,
                                                    color=COR_TEXTO,
                                                    height=26,
                                                    on_click=lambda ev, f_obj=fm: (
                                                        self.page.pop_dialog(),
                                                        _abrir_editar_data(f_obj),
                                                    ),
                                                ),
                                                self._pill_btn(
                                                    "🎬 Ver / 🎟️",
                                                    COR_BOTAO,
                                                    color="white",
                                                    height=26,
                                                    on_click=lambda ev, f_obj=fm: _ir_filme(f_obj),
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

        lista_timeline.controls = controles_tl
        self._abrir_dialogo(
            "📅 Diário de Sessões",
            ft.Container(
                height=380,
                content=lista_timeline,
            ),
        )

    def _abrir_quiz(self):
        # Monta o pool inicial com Meus Filmes + resultados carregados
        pool_map = {}
        for fonte in (carregar_favoritos(), self.resultados):
            for f in fonte:
                if isinstance(f, dict) and f.get("id") and f.get("title") and (f.get("overview") or f.get("poster_path")):
                    pool_map[f["id"]] = f

        cfg = carregar_config_app()
        estado = {
            "modo": "poster" if HAS_PIL else "sinopse",
            "pontos": 0,
            "streak": 0,
            "recorde": int(cfg.get("quiz_recorde", 0)),
            "dica_nivel": 1,
            "correto": None,
            "opcoes": [],
            "respondido": False,
            "poster_bytes": None,
        }

        lbl_placar = ft.Text("", color="#f0c040", weight=ft.FontWeight.BOLD, size=12)
        area_pergunta = ft.Column(
            tight=True,
            spacing=8,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )

        btn_modo_poster = self._pill_btn(
            "🖼️ Pôster Secreto",
            COR_DESTAQUE if estado["modo"] == "poster" else COR_BORDA,
            color="white",
            height=28,
        )
        btn_modo_sinopse = self._pill_btn(
            "📖 Sinopse Secreta",
            COR_DESTAQUE if estado["modo"] == "sinopse" else COR_BORDA,
            color="white",
            height=28,
        )

        def _atualizar_placar():
            lbl_placar.value = (
                f"🏆 Pontos: {estado['pontos']}  •  🔥 Sequência: {estado['streak']}  •  👑 Recorde: {estado['recorde']}"
            )

        def _gerar_poster_pixelado(raw_bytes: bytes, nivel: int) -> bytes:
            if not HAS_PIL or not raw_bytes:
                return raw_bytes
            try:
                im = Image.open(BytesIO(raw_bytes)).convert("RGB")
                if nivel >= 4:
                    out = im
                else:
                    # Nível 1 = bem pixelado (9x13), Nível 2 = médio (18x27), Nível 3 = quase nítido (34x51)
                    grade = {1: (9, 13), 2: (18, 27), 3: (34, 51)}.get(nivel, (18, 27))
                    peq = im.resize(grade, Image.Resampling.BILINEAR)
                    out = peq.resize(im.size, Image.Resampling.NEAREST)
                b = BytesIO()
                out.save(b, "PNG")
                return b.getvalue()
            except Exception:
                return raw_bytes

        def _mascarar_sinopse(sinopse: str, titulo: str) -> str:
            if not sinopse:
                return "Sinopse misteriosa! Use as dicas de ano e gênero para adivinhar."
            texto = sinopse
            palavras = [p for p in re.split(r"\W+", titulo or "") if len(p) >= 4]
            for pal in palavras:
                texto = re.sub(re.escape(pal), "████", texto, flags=re.IGNORECASE)
            return texto

        def _renderizar_rodada():
            _atualizar_placar()
            correto = estado["correto"]
            if not correto:
                area_pergunta.controls = [
                    ft.Text("Carregando filmes para o Quiz...", color=COR_DESTAQUE, size=13)
                ]
                return

            nivel = estado["dica_nivel"]
            valendo = max(10, 40 - nivel * 10)
            ano = (correto.get("release_date") or "")[:4] or "—"
            nota = correto.get("vote_average", 0)
            gens = correto.get("generos") or [
                _GENEROS_POR_ID[gid] for gid in correto.get("genre_ids", []) if gid in _GENEROS_POR_ID
            ]
            str_gens = ", ".join(gens[:3]) if gens else "Cinema"

            controles_q = []
            if estado["modo"] == "poster" and estado["poster_bytes"]:
                nivel_img = 4 if estado["respondido"] else nivel
                img_bytes = _gerar_poster_pixelado(estado["poster_bytes"], nivel_img)
                controles_q.append(
                    ft.Image(
                        src=img_bytes,
                        width=125,
                        height=188,
                        fit=ft.BoxFit.COVER,
                        border_radius=10,
                    )
                )
                dicas_txt = [f"🎯 Valendo +{valendo} pts"]
                if nivel >= 1:
                    dicas_txt.append(f"🎭 {str_gens}")
                if nivel >= 2:
                    dicas_txt.append(f"📅 Ano: {ano} • ★ {nota:.1f}")
                controles_q.append(
                    ft.Text("  •  ".join(dicas_txt), color=COR_DESTAQUE, size=11, weight=ft.FontWeight.BOLD)
                )
                if nivel >= 3 or estado["respondido"]:
                    sin_curta = _mascarar_sinopse(correto.get("overview", ""), correto.get("title", ""))[:130]
                    controles_q.append(
                        ft.Text(
                            f'"{sin_curta}..."',
                            color=COR_TEXTO_FRACO,
                            size=11,
                            italic=True,
                            text_align=ft.TextAlign.CENTER,
                        )
                    )
            else:
                sin_mask = _mascarar_sinopse(correto.get("overview", ""), correto.get("title", ""))
                if len(sin_mask) > 220:
                    sin_mask = sin_mask[:220] + "..."
                controles_q.append(
                    ft.Container(
                        bgcolor=COR_BG,
                        border=ft.Border.all(1, COR_BORDA),
                        border_radius=8,
                        padding=10,
                        content=ft.Text(sin_mask, color=COR_TEXTO, size=12, italic=True),
                    )
                )
                dicas_s = [f"🎯 Valendo +{valendo} pts", f"🎭 {str_gens}"]
                if nivel >= 2:
                    dicas_s.append(f"📅 Ano: {ano} • ★ {nota:.1f}")
                if nivel >= 3:
                    inicial = (correto.get("title") or "?")[0].upper()
                    dicas_s.append(f"🔤 Começa com '{inicial}'")
                controles_q.append(
                    ft.Text("  •  ".join(dicas_s), color=COR_DESTAQUE, size=11, weight=ft.FontWeight.BOLD)
                )

            if not estado["respondido"] and nivel < 3:
                controles_q.append(
                    self._pill_btn(
                        "💡 Melhorar Dica (-10 pts)",
                        "#f59e0b",
                        color="#111111",
                        height=28,
                        on_click=lambda e: _pedir_dica(),
                    )
                )

            for opc in estado["opcoes"]:
                eh_certo = opc.get("id") == correto.get("id")
                if estado["respondido"]:
                    cor_btn = COR_BOTAO if eh_certo else COR_BORDA
                else:
                    cor_btn = COR_BG
                controles_q.append(
                    ft.Container(
                        width=280,
                        bgcolor=cor_btn,
                        border=ft.Border.all(1, "#4ade80" if (estado["respondido"] and eh_certo) else COR_BORDA),
                        border_radius=8,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        ink=not estado["respondido"],
                        on_click=(lambda e, o=opc: _responder(o)) if not estado["respondido"] else None,
                        content=ft.Text(
                            opc.get("title", ""),
                            color="white",
                            weight=ft.FontWeight.BOLD,
                            size=12,
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            text_align=ft.TextAlign.CENTER,
                        ),
                    )
                )

            if estado["respondido"]:
                controles_q.append(
                    self._pill_btn(
                        "▶️ Próximo Filme",
                        COR_DESTAQUE,
                        color="white",
                        height=34,
                        on_click=lambda e: _nova_pergunta(),
                    )
                )

            area_pergunta.controls = controles_q
            try:
                self.page.update()
            except Exception:
                pass

        def _pedir_dica():
            if estado["dica_nivel"] < 3 and not estado["respondido"]:
                estado["dica_nivel"] += 1
                _renderizar_rodada()

        def _responder(escolhido):
            if estado["respondido"]:
                return
            estado["respondido"] = True
            correto = estado["correto"]
            valendo = max(10, 40 - estado["dica_nivel"] * 10)
            if escolhido.get("id") == correto.get("id"):
                estado["pontos"] += valendo
                estado["streak"] += 1
                if estado["pontos"] > estado["recorde"]:
                    estado["recorde"] = estado["pontos"]
                    cfg_atual = carregar_config_app()
                    cfg_atual["quiz_recorde"] = estado["recorde"]
                    salvar_config_app(cfg_atual)
                self._notificar(f"✅ Acertou! +{valendo} pontos!", COR_BOTAO)
            else:
                estado["streak"] = 0
                self._notificar(f"❌ Errou! Era: {correto.get('title', '')}", COR_FAVORITO)
            _renderizar_rodada()

        def _nova_pergunta():
            estado["respondido"] = False
            estado["dica_nivel"] = 1
            estado["poster_bytes"] = None

            def _prep_bg():
                # Se o pool tiver poucos filmes, busca populares do TMDB
                if len(pool_map) < 10 and api_key():
                    try:
                        pop = _api_get("/movie/top_rated").get("results", [])
                        for f in pop:
                            if f.get("id") and f.get("title") and (f.get("overview") or f.get("poster_path")):
                                pool_map[f["id"]] = f
                    except Exception:
                        pass

                candidatos = list(pool_map.values())
                if len(candidatos) < 4:
                    area_pergunta.controls = [
                        ft.Text(
                            "Busque ou favorite pelo menos 4 filmes para jogar o Quiz!",
                            color=COR_FAVORITO,
                            size=13,
                            text_align=ft.TextAlign.CENTER,
                        )
                    ]
                    try:
                        self.page.update()
                    except Exception:
                        pass
                    return

                amostra = random.sample(candidatos, 4)
                correto = amostra[0]
                opcoes = list(amostra)
                random.shuffle(opcoes)
                estado["correto"] = correto
                estado["opcoes"] = opcoes

                if estado["modo"] == "poster" and correto.get("poster_path"):
                    estado["poster_bytes"] = baixar_imagem(correto.get("poster_path"), POSTER_THUMB)

                _renderizar_rodada()

            self.page.run_thread(_prep_bg)

        def _trocar_modo(novo_modo: str):
            if novo_modo == "poster" and not HAS_PIL:
                self._notificar("Modo Pôster requer Pillow.", COR_FAVORITO)
                return
            estado["modo"] = novo_modo
            btn_modo_poster.bgcolor = COR_DESTAQUE if novo_modo == "poster" else COR_BORDA
            btn_modo_sinopse.bgcolor = COR_DESTAQUE if novo_modo == "sinopse" else COR_BORDA
            _nova_pergunta()

        btn_modo_poster.on_click = lambda e: _trocar_modo("poster")
        btn_modo_sinopse.on_click = lambda e: _trocar_modo("sinopse")

        _atualizar_placar()
        self._abrir_dialogo(
            "🎮 Quiz: Que Filme é Esse?",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    lbl_placar,
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=6,
                        controls=[btn_modo_poster, btn_modo_sinopse],
                    ),
                    area_pergunta,
                ],
            ),
        )
        _nova_pergunta()

    async def _exportar_dados(self, formato: str):
        """Exporta o backup completo (JSON: filmes, séries e lembretes) ou a planilha CSV dos filmes."""
        if formato == "json":
            backup = montar_backup_completo()
            if not backup["filmes"] and not backup["series"]:
                self._notificar("Sua lista ainda está vazia para exportar!", COR_FAVORITO)
                return
            dados = json.dumps(backup, ensure_ascii=False, indent=2).encode("utf-8")
            nome = f"tmdb_backup_{date.today():%Y%m%d}.json"
            mime = "application/json"
            resumo = f"{len(backup['filmes'])} filmes e {len(backup['series'])} séries"
        else:
            favoritos = carregar_favoritos()
            if not favoritos:
                self._notificar("Sua lista ainda está vazia para exportar!", COR_FAVORITO)
                return
            dados = gerar_csv_favoritos(favoritos)
            nome = "meus_filmes.csv"
            mime = "text/csv"
            resumo = f"{len(favoritos)} filmes"

        async def _compartilhar():
            await self.share.share_files([ft.ShareFile(data=dados, mime_type=mime, name=nome)], text=nome)
            if formato == "json":
                registrar_backup_externo()

        try:
            if self.page.platform.is_mobile():
                await _compartilhar()
                return
            caminho = await self.file_picker.save_file(
                dialog_title="Exportar Meus Filmes",
                file_name=nome,
                allowed_extensions=[formato],
                src_bytes=dados,
            )
            if caminho:
                if not Path(caminho).exists():
                    Path(caminho).write_bytes(dados)
                if formato == "json":
                    registrar_backup_externo()
                self._notificar(f"💾 {resumo} exportados para {Path(caminho).name}", COR_BOTAO)
        except Exception:
            await _compartilhar()

    def _abrir_dialog_exportar(self):
        dias = dias_desde_backup_externo()
        if dias is None:
            txt_ultimo = "⚠️ Você ainda não exportou nenhum backup."
        elif dias == 0:
            txt_ultimo = "✅ Último backup: hoje."
        else:
            txt_ultimo = f"🕘 Último backup: há {dias} dia(s)."
        copias = listar_backups_automaticos()

        async def _exportar(formato: str):
            self.page.pop_dialog()
            await self._exportar_dados(formato)

        async def _importar(substituir: bool):
            self.page.pop_dialog()
            try:
                dados_imp = await self._escolher_json("Selecione o arquivo JSON de backup")
                if dados_imp is None:
                    return
                filmes_imp = extrair_filmes_backup(dados_imp)
                if filmes_imp is None:
                    raise ValueError("O arquivo não é um backup do TMDB Buscador.")
                adic, atual = importar_favoritos_json(filmes_imp, substituir=substituir)
                n_series = importar_extras_backup(dados_imp, substituir=substituir)
                extra = f" e {n_series} série(s)" if n_series else ""
                self._atualizar_lista_favoritos()
                if substituir:
                    self._notificar(f"🔄 Backup restaurado com {adic} filme(s){extra}!", COR_BOTAO)
                else:
                    self._notificar(
                        f"📥 Importação concluída: +{adic} novo(s), {atual} atualizado(s){extra}!",
                        COR_BOTAO,
                    )
            except Exception as ex:
                self._notificar(f"Erro ao importar JSON: {ex}", COR_FAVORITO)

        async def _exportar_json(e):
            await _exportar("json")

        async def _exportar_csv(e):
            await _exportar("csv")

        async def _importar_mesclar(e):
            await _importar(substituir=False)

        async def _importar_substituir(e):
            await _importar(substituir=True)

        self._abrir_dialogo(
            "💾 Backup: Exportar e Importar",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=10,
                controls=[
                    ft.Text(txt_ultimo, color=COR_NOTA_PESSOAL if dias is None or dias >= BACKUP_LEMBRAR_DIAS else "#4ade80", size=12, weight=ft.FontWeight.BOLD),
                    ft.Text(
                        "Guarde o arquivo no Google Drive, no e-mail ou no WhatsApp: se o app for desinstalado, "
                        "os dados salvos só no celular são apagados.",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    ft.Text(
                        "📤 Exportar (o JSON leva filmes, séries e lembretes, e serve para o 🤝 Match Amigo):",
                        color=COR_TEXTO,
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Row(
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                        controls=[
                            self._pill_btn(
                                "📦 Exportar JSON",
                                COR_BOTAO,
                                color="white",
                                height=34,
                                on_click=_exportar_json,
                            ),
                            self._pill_btn(
                                "📊 Exportar CSV (Excel)",
                                COR_DESTAQUE,
                                color="white",
                                height=34,
                                on_click=_exportar_csv,
                            ),
                        ],
                    ),
                    ft.Divider(color=COR_BORDA, height=8),
                    ft.Text(
                        "📥 Importar / Restaurar lista de um arquivo JSON:",
                        color=COR_TEXTO,
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Row(
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                        controls=[
                            self._pill_btn(
                                "📥 Importar (Mesclar)",
                                "#0d9488",
                                color="white",
                                height=34,
                                on_click=_importar_mesclar,
                            ),
                            self._pill_btn(
                                "🔄 Restaurar (Substituir)",
                                "#e11d48",
                                color="white",
                                height=34,
                                on_click=_importar_substituir,
                            ),
                        ],
                    ),
                    ft.Divider(color=COR_BORDA, height=8),
                    ft.Text(
                        f"🗂️ Cópias automáticas no aparelho ({len(copias)} de até {BACKUP_MAX_COPIAS} dias):",
                        color=COR_TEXTO,
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    ),
                    self._pill_btn(
                        "🕘 Ver / Restaurar cópias",
                        COR_BORDA,
                        color=COR_TEXTO,
                        height=34,
                        disabled=not copias,
                        on_click=lambda e: self._abrir_backups_automaticos(),
                    ),
                ],
            ),
            fechar="Cancelar",
        )

    # --- Rotina ao abrir o app: cópia automática, lembretes e aviso de backup ---

    def _avisar_offline(self):
        agora = time.monotonic()
        if agora - self._ultimo_aviso_offline > 60:
            self._ultimo_aviso_offline = agora
            self._notificar("📴 Sem internet: mostrando o que já estava salvo no aparelho.", "#475569")

    def _voltar_um_nivel(self) -> bool:
        """Volta uma tela dentro do app. Retorna False quando já está no início do Explorar."""
        if self.current_view == "detalhe":
            self._voltar()
        elif self.current_view == "serie_detalhe":
            self._voltar_series()
        elif self.current_view == "pessoa":
            self._voltar_pessoa()
        elif self.current_view != "lista" or self.page.navigation_bar.selected_index != 0:
            self.page.navigation_bar.selected_index = 0
            self._show_view("lista")
        elif self.filtros_container.visible:
            self._toggle_filtros()
        else:
            return False
        return True

    async def _on_voltar_sistema(self, e):
        """Botão/gesto voltar do Android. No início do Explorar, só fecha o app com dois toques seguidos."""
        sair = False
        if not self._voltar_um_nivel():
            agora = time.monotonic()
            sair = agora - self._ultimo_voltar < 2.5
            self._ultimo_voltar = agora
            if not sair:
                self._notificar("Toque em voltar de novo para sair", COR_BORDA)
        await e.control.confirm_pop(sair)

    def _baixar_capas_bg(self):
        """Guarda no aparelho as capas de Meus Filmes e Minhas Séries, para aparecerem sem internet."""
        caminhos = [f.get("poster_path") for f in carregar_favoritos()] + [s.get("poster_path") for s in carregar_series()]
        for caminho in caminhos:
            if caminho and isinstance(src_imagem(caminho), str):
                baixar_imagem(caminho, POSTER_THUMB)

    def _rotina_inicial_bg(self):
        criar_backup_automatico()
        limpar_cache()
        avisos = []
        if api_key():
            try:
                avisos = verificar_lembretes()
            except Exception:
                avisos = []
        if avisos:
            self._mostrar_avisos_lembretes(avisos)
        self._lembrar_backup_se_preciso()
        self._baixar_capas_bg()

    def _lembrar_backup_se_preciso(self):
        if len(carregar_favoritos()) + len(carregar_series()) < 3:
            return
        dias = dias_desde_backup_externo()
        if dias is not None and dias < BACKUP_LEMBRAR_DIAS:
            return
        cfg = carregar_config_app()
        try:
            if (date.today() - date.fromisoformat(cfg.get("backup_lembrado_em", ""))).days < 7:
                return
        except ValueError:
            pass
        cfg["backup_lembrado_em"] = date.today().isoformat()
        salvar_config_app(cfg)

        texto = (
            "💾 Você ainda não fez backup da sua lista."
            if dias is None
            else f"💾 Faz {dias} dias desde o seu último backup."
        )

        async def _fazer_backup(e):
            await self._exportar_dados("json")

        try:
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(
                        f"{texto} Se o app for desinstalado, a lista se perde.",
                        color="white",
                        weight=ft.FontWeight.W_600,
                    ),
                    bgcolor="#1e3a8a",
                    duration=12000,
                    action=ft.SnackBarAction(label="Fazer agora", text_color="#facc15", on_click=_fazer_backup),
                )
            )
        except Exception:
            pass

    def _linha_lista_dialogo(self, titulo: str, subtitulo: str, on_abrir=None, on_remover=None):
        """Linha tocável usada nas listas de lembretes, especiais e cópias de backup."""
        controles = [
            ft.Column(
                expand=True,
                spacing=1,
                controls=[
                    ft.Text(titulo, color="white", size=13, weight=ft.FontWeight.BOLD, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(subtitulo, color=COR_TEXTO_FRACO, size=11, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                ],
            )
        ]
        if on_remover:
            controles.append(
                ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_color=COR_TEXTO_FRACO, icon_size=18, on_click=on_remover)
            )
        return ft.Container(
            bgcolor=COR_BG,
            border=ft.Border.all(1, COR_BORDA),
            border_radius=8,
            padding=ft.Padding.only(left=10, right=2, top=6, bottom=6),
            ink=on_abrir is not None,
            on_click=on_abrir,
            content=ft.Row(spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=controles),
        )

    # --- Lembretes de estreia, streaming e episódios novos ---

    def _toggle_lembrete(self, estreia_iso: str, vai_estrear: bool, sem_streaming: bool):
        filme = self.filme_atual
        if not filme:
            return
        titulo = filme.get("title", "")
        if remover_lembrete(filme.get("id")):
            self._notificar(f"🔕 Lembrete removido: {titulo}", COR_BORDA)
        else:
            criar_lembrete(filme, estreia_iso, vai_estrear, sem_streaming)
            partes = []
            if vai_estrear:
                partes.append(f"quando estrear ({formatar_data_br(estreia_iso)})")
            if sem_streaming:
                partes.append("quando chegar a um streaming")
            self._notificar(f"🔔 Vou te avisar {' e '.join(partes)}.", "#b45309")
        self._reconstruir_detalhe_ui()

    def _mostrar_avisos_lembretes(self, avisos: list):
        def _abrir(aviso):
            def _handler(e):
                self.page.pop_dialog()
                if aviso.get("serie"):
                    self._carregar_detalhes_serie(aviso["serie"])
                else:
                    self._carregar_detalhes(aviso["filme"])
            return _handler

        linhas = [
            self._linha_lista_dialogo(f"{a['emoji']} {a['texto']}", "Toque para ver os detalhes", on_abrir=_abrir(a))
            for a in avisos
        ]
        self._abrir_dialogo(
            "🔔 Novidades dos seus lembretes",
            ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, spacing=8, controls=linhas),
        )

    def _abrir_lembretes(self):
        lembretes = sorted(carregar_lembretes(), key=lambda lb: lb.get("estreia_br") or "9999")
        hoje = date.today().isoformat()
        series_prox = sorted(
            (s for s in carregar_series() if ((s.get("proximo_ep") or {}).get("data") or "") >= hoje),
            key=lambda s: s["proximo_ep"]["data"],
        )

        def _abrir_filme(lb):
            def _handler(e):
                self.page.pop_dialog()
                self._carregar_detalhes(lb)
            return _handler

        def _remover(lb):
            def _handler(e):
                remover_lembrete(lb.get("id"))
                self.page.pop_dialog()
                self._notificar(f"🔕 Lembrete removido: {lb.get('title', '')}", COR_BORDA)
                self._abrir_lembretes()
            return _handler

        def _abrir_serie(serie):
            def _handler(e):
                self.page.pop_dialog()
                self._carregar_detalhes_serie(serie)
            return _handler

        def _verificar(e):
            self.page.pop_dialog()
            self._notificar("🔄 Verificando seus lembretes...", COR_DESTAQUE)

            def _exec():
                try:
                    avisos = verificar_lembretes()
                except Exception as ex:
                    self._tratar_erro(ex, "Erro ao verificar os lembretes.")
                    return
                if avisos:
                    self._mostrar_avisos_lembretes(avisos)
                else:
                    self._notificar("Nada novo por enquanto. Te aviso quando tiver! 🔔", COR_BORDA)

            self.page.run_thread(_exec)

        controles = [
            ft.Text(
                "Os avisos aparecem quando você abre o app: com ele fechado, o Android não deixa ele conferir sozinho.",
                color=COR_TEXTO_FRACO,
                size=11,
            ),
            ft.Text("🎬 Filmes", color=COR_TEXTO, size=13, weight=ft.FontWeight.BOLD),
        ]
        if lembretes:
            for lb in lembretes:
                pendentes = []
                if lb.get("avisar_estreia"):
                    pendentes.append(f"🍿 Estreia em {formatar_data_br(lb.get('estreia_br'))}")
                if lb.get("avisar_streaming"):
                    pendentes.append("📺 Aguardando chegar ao streaming")
                controles.append(
                    self._linha_lista_dialogo(
                        lb.get("title") or "Filme",
                        "  •  ".join(pendentes),
                        on_abrir=_abrir_filme(lb),
                        on_remover=_remover(lb),
                    )
                )
        else:
            controles.append(
                ft.Text(
                    "Nenhum lembrete. Abra um filme que ainda vai estrear (ou que não está em nenhum streaming) "
                    "e toque em 🔔 Me avise.",
                    color=COR_TEXTO_FRACO,
                    size=12,
                )
            )

        controles.append(ft.Text("📺 Próximos episódios das suas séries", color=COR_TEXTO, size=13, weight=ft.FontWeight.BOLD))
        if series_prox:
            for serie in series_prox:
                pe = serie["proximo_ep"]
                controles.append(
                    self._linha_lista_dialogo(
                        serie.get("name") or "Série",
                        f"🆕 T{pe.get('temporada')}E{pe.get('episodio')} em {formatar_data_br(pe.get('data'))}",
                        on_abrir=_abrir_serie(serie),
                    )
                )
        else:
            controles.append(
                ft.Text(
                    "Acompanhe séries na aba 📺 Séries para ver aqui quando sai episódio novo.",
                    color=COR_TEXTO_FRACO,
                    size=12,
                )
            )

        self._abrir_dialogo(
            "🔔 Lembretes",
            ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, spacing=8, controls=controles),
            acoes=[
                ft.TextButton(content="🔄 Verificar agora", on_click=_verificar),
            ],
        )

    # --- Datas especiais (seção sazonal) ---

    def _abrir_especial(self, esp: dict):
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        self._contexto_raiox = None
        self._atualizar_estilo_streaming("")
        token = self._next_search_token()
        self.page.navigation_bar.selected_index = 0
        titulo = f"{esp['emoji']} {esp['titulo']}"
        self._set_status(f"Carregando {esp['titulo']}...", esp["cor"], carregando=True)

        def _exec():
            try:
                params = parametros_especial(esp)
                data = _api_get("/discover/movie", params)
                if self._search_token != token:
                    return
                self.resultados = data.get("results", [])
                self._busca_paginacao = {
                    "endpoint": "/discover/movie",
                    "params": params,
                    "page": 1,
                    "total_pages": min(data.get("total_pages", 1), 20),
                    "label": titulo,
                }
                self._mostrar_lista(titulo)
                self._set_status(f"{len(self.resultados)} filmes")
            except Exception as e:
                self._tratar_erro(e, f"Erro ao carregar {esp['titulo']}.", token=token)

        self.page.run_thread(_exec)

    def _abrir_dialog_especiais(self):
        atual = especial_ativo()

        def _periodo(esp):
            ini_m, ini_d = esp["inicio"].split("-")
            fim_m, fim_d = esp["fim"].split("-")
            return f"{ini_d}/{ini_m} a {fim_d}/{fim_m}"

        def _abrir(esp):
            def _handler(e):
                self.page.pop_dialog()
                self._abrir_especial(esp)
            return _handler

        linhas = []
        for esp in ESPECIAIS_SAZONAIS:
            agora = atual is not None and esp["id"] == atual["id"]
            linhas.append(
                self._linha_lista_dialogo(
                    f"{esp['emoji']} {esp['titulo']}" + ("  •  AGORA" if agora else ""),
                    _periodo(esp),
                    on_abrir=_abrir(esp),
                )
            )
        self._abrir_dialogo(
            "📅 Datas Especiais",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Text(
                        "O especial da época aparece sozinho como o primeiro atalho do Explorar. "
                        "Aqui você abre qualquer um quando quiser.",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    *linhas,
                ],
            ),
        )

    # --- Cópias automáticas de backup ---

    def _abrir_backups_automaticos(self):
        self.page.pop_dialog()
        copias = listar_backups_automaticos()

        def _resumo(arq: Path):
            try:
                dados = json.loads(arq.read_text(encoding="utf-8"))
                return dados, f"{len(extrair_filmes_backup(dados) or [])} filmes  •  {len(dados.get('series') or [])} séries"
            except (OSError, ValueError, AttributeError):
                return None, "Arquivo ilegível"

        def _confirmar(arq: Path, dados, data_txt: str):
            def _handler(e):
                def _restaurar(ev):
                    self.page.pop_dialog()
                    filmes = extrair_filmes_backup(dados) or []
                    importar_favoritos_json(filmes, substituir=True)
                    importar_extras_backup(dados, substituir=True)
                    self._atualizar_lista_favoritos()
                    self._notificar(f"🔄 Lista restaurada para a cópia de {data_txt}!", COR_BOTAO)

                self.page.pop_dialog()
                self._abrir_dialogo(
                    "Restaurar esta cópia?",
                    ft.Text(
                        f"Sua lista atual será trocada pela cópia de {data_txt}. "
                        "O que você mudou depois disso será perdido.",
                        color=COR_TEXTO,
                        size=13,
                    ),
                    acoes=[
                        ft.Button(content="Restaurar", bgcolor="#e11d48", color="white", on_click=_restaurar),
                    ],
                    fechar="Cancelar",
                )
            return _handler

        linhas = []
        for arq in copias:
            data_txt = formatar_data_br(arq.stem.replace("backup_", ""), arq.stem)
            dados, resumo = _resumo(arq)
            linhas.append(
                self._linha_lista_dialogo(
                    f"🗂️ {data_txt}",
                    resumo,
                    on_abrir=_confirmar(arq, dados, data_txt) if dados is not None else None,
                )
            )
        self._abrir_dialogo(
            "🕘 Cópias automáticas",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=[
                    ft.Text(
                        "O app guarda uma cópia por dia no aparelho. Elas servem para desfazer um erro, "
                        "mas somem se o app for desinstalado: para isso, use o 📦 Exportar JSON.",
                        color=COR_TEXTO_FRACO,
                        size=11,
                    ),
                    *(linhas or [ft.Text("Nenhuma cópia ainda.", color=COR_TEXTO_FRACO, size=12)]),
                ],
            ),
        )

    # --- Séries ---

    def _build_series_views(self):
        self.entry_busca_serie = ft.TextField(
            hint_text="Buscar série no TMDB...",
            expand=True,
            height=40,
            bgcolor=COR_CARD,
            color="white",
            cursor_color="white",
            text_size=13,
            border_radius=20,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            prefix_icon=ft.Icons.SEARCH,
            on_submit=lambda e: self._buscar_series(),
        )
        btn_buscar_serie = ft.IconButton(
            icon=ft.Icons.SEARCH,
            bgcolor=COR_BOTAO,
            icon_color="white",
            icon_size=18,
            width=38,
            height=38,
            tooltip="Buscar série",
            on_click=lambda e: self._buscar_series(),
        )

        self.btns_aba_series = {}
        abas = []
        for chave, texto, cor in (
            ("minhas", "❤️ Minhas Séries", COR_FAVORITO),
            ("alta", "🔥 Em Alta", COR_TRENDING),
            ("avaliadas", "⭐ Mais Bem Avaliadas", "#ca8a04"),
            ("no_ar", "📡 No Ar Hoje", "#0284c7"),
        ):
            btn = self._pill_btn(
                texto, COR_BORDA, color=COR_TEXTO, height=30, on_click=lambda e, k=chave: self._carregar_aba_series(k)
            )
            self.btns_aba_series[chave] = (btn, cor)
            abas.append(btn)

        self.lbl_series_titulo = ft.Text(
            "Séries", size=15, weight=ft.FontWeight.BOLD, color="white", max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True
        )
        self.lbl_series_status = ft.Text("", size=11, color=COR_TEXTO_FRACO, max_lines=1)
        self.series_progress = ft.ProgressBar(color=COR_DESTAQUE, bgcolor=COR_BORDA, visible=False, bar_height=3)
        self.serie_detalhe_progress = ft.ProgressBar(color=COR_DESTAQUE, bgcolor=COR_BORDA, visible=False, bar_height=3)
        self.series_items = ft.ListView(expand=True, spacing=8, padding=ft.Padding.only(bottom=14))

        self.series_view = ft.Column(
            expand=True,
            spacing=6,
            controls=[
                ft.Container(
                    padding=ft.Padding.only(top=8),
                    content=ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[ft.Icon(ft.Icons.LIVE_TV, color=COR_DESTAQUE, size=22), self.entry_busca_serie, btn_buscar_serie],
                    ),
                ),
                ft.Row(scroll=ft.ScrollMode.AUTO, wrap=False, spacing=6, controls=abas),
                self.series_progress,
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[self.lbl_series_titulo, self.lbl_series_status],
                ),
                self.series_items,
            ],
        )

        self.serie_detalhe_scroll = ft.ListView(expand=True, spacing=10, padding=ft.Padding.only(top=8, bottom=16))
        self.serie_detalhe_view = ft.Column(
            expand=True, spacing=0, controls=[self.serie_detalhe_progress, self.serie_detalhe_scroll]
        )

    def _set_status_series(self, texto: str, cor: str = COR_TEXTO_FRACO, carregando: bool = False):
        self.lbl_series_status.value = texto
        self.lbl_series_status.color = cor
        self.series_progress.visible = carregando
        self.serie_detalhe_progress.visible = carregando
        try:
            self.page.update()
        except Exception:
            pass

    def _show_series(self):
        if self._aba_series == "minhas" and not carregar_series():
            self._aba_series = "alta"
        self._show_view("series")
        self._carregar_aba_series(self._aba_series)

    def _atualizar_estilo_abas_series(self, aba: str):
        for chave, (btn, cor) in self.btns_aba_series.items():
            ativo = chave == aba
            btn.bgcolor = cor if ativo else COR_BORDA
            btn.color = "white" if ativo else COR_TEXTO
            if isinstance(btn.content, ft.Text):
                btn.content.color = "white" if ativo else COR_TEXTO

    def _carregar_aba_series(self, aba: str):
        self._aba_series = aba
        self._atualizar_estilo_abas_series(aba)
        if aba == "minhas":
            self._series_token += 1
            self._mostrar_minhas_series()
            return
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        path, params, titulo = {
            "alta": ("/trending/tv/week", {}, "🔥 Séries em Alta da Semana"),
            "avaliadas": ("/tv/top_rated", {}, "⭐ Séries Mais Bem Avaliadas"),
            "no_ar": ("/tv/airing_today", {"timezone": "America/Sao_Paulo"}, "📡 Episódios no Ar Hoje"),
        }[aba]
        self._buscar_series_bg(path, params, titulo)

    def _buscar_series(self):
        query = (self.entry_busca_serie.value or "").strip()
        if not query:
            return
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        self._aba_series = "busca"
        self._atualizar_estilo_abas_series("busca")
        self._buscar_series_bg("/search/tv", {"query": query}, f'Resultados: "{query}"')

    def _buscar_series_bg(self, path: str, params: dict, titulo: str):
        self._series_token += 1
        token = self._series_token
        self._set_status_series("Carregando...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                resultados = _api_get(path, params).get("results", [])
                if token == self._series_token:
                    self._mostrar_series(resultados, titulo)
            except Exception as e:
                if token == self._series_token:
                    self._set_status_series("")
                    self._tratar_erro(e, "Erro ao carregar séries.")

        self.page.run_thread(_exec)

    def _mostrar_series(self, series: list, titulo: str, vazio: str = "Nenhuma série encontrada."):
        self._series_lista_atual = (series, titulo)
        self.lbl_series_titulo.value = titulo
        if series:
            self.series_items.controls = [self._criar_card_serie(s, i) for i, s in enumerate(series, 1)]
        else:
            self.series_items.controls = [
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(vazio, color=COR_TEXTO_FRACO, size=13, text_align=ft.TextAlign.CENTER),
                )
            ]
        self._set_status_series(f"{len(series)} séries" if series else "")

    def _mostrar_minhas_series(self):
        series = carregar_series()
        series.sort(key=lambda s: s.get("ultimo_visto_em") or s.get("adicionado_em") or "", reverse=True)

        def _grupo(s):
            vistos, total = contar_episodios_vistos(s), s.get("total_episodios") or 0
            if vistos and (not total or vistos < total):
                return 0
            return 1 if not vistos else 2

        series.sort(key=_grupo)
        self._mostrar_series(
            series,
            f"❤️ Minhas Séries ({len(series)})",
            vazio="Você ainda não acompanha nenhuma série.\nBusque uma série e toque em ♡ Acompanhar, "
            "ou marque os episódios que já viu.",
        )

    def _selo(self, texto: str, cor_texto: str, cor_fundo: str = "#1f2937"):
        return ft.Container(
            bgcolor=cor_fundo,
            border_radius=6,
            padding=ft.Padding.symmetric(horizontal=7, vertical=2),
            content=ft.Text(texto, color=cor_texto, size=11, weight=ft.FontWeight.BOLD),
        )

    def _criar_card_serie(self, serie: dict, index: int):
        salva = obter_serie(serie.get("id")) or {}
        dados = {**serie, **salva}
        ano = (dados.get("first_air_date") or "")[:4] or "—"
        thumb = self._miniatura(dados.get("poster_path"), "📺")

        selos = [self._selo(f"★ {dados.get('vote_average', 0):.1f}", "#f0c040")]
        barra_progresso = None
        if salva:
            vistos, total = contar_episodios_vistos(salva), salva.get("total_episodios") or 0
            if total and vistos >= total:
                selos.append(self._selo("✓ Concluída", "#4ade80", "#064e3b"))
            elif vistos:
                selos.append(self._selo(f"▶ {vistos}/{total or '?'} eps", COR_DESTAQUE, "#1e293b"))
                prox = proximo_episodio_para_ver(salva)
                if prox:
                    selos.append(self._selo(f"Continuar: T{prox[0]}E{prox[1]}", "#c084fc", "#2e1065"))
            else:
                selos.append(self._selo("♡ Quero ver", COR_DESTAQUE, "#1e293b"))
            pe = salva.get("proximo_ep") or {}
            if (pe.get("data") or "") >= date.today().isoformat():
                selos.append(self._selo(f"🆕 T{pe.get('temporada')}E{pe.get('episodio')} em {formatar_data_br(pe['data'])[:5]}", "#facc15"))
            if total:
                barra_progresso = ft.ProgressBar(value=min(vistos / total, 1), color=COR_BOTAO, bgcolor=COR_BORDA, bar_height=4)

        col_info = [
            ft.Text(
                f"{index}. {dados.get('name', 'Sem título')} ({ano})",
                color="white",
                weight=ft.FontWeight.BOLD,
                size=14,
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            ft.Row(spacing=6, run_spacing=4, wrap=True, controls=selos),
        ]
        if barra_progresso:
            col_info.append(barra_progresso)
        overview = (dados.get("overview") or "").strip()
        if overview:
            col_info.append(
                ft.Text(overview, color=COR_TEXTO_FRACO, size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
            )

        return _card(
            padding=10,
            ink=True,
            on_click=lambda e, s=dados: self._carregar_detalhes_serie(s),
            content=ft.Row(
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[thumb, ft.Column(expand=True, spacing=4, controls=col_info)],
            ),
        )

    @staticmethod
    def _campos_serie_tmdb(det: dict) -> dict:
        """Dados do TMDB guardados em Minhas Séries (contagens, status e próximo episódio)."""
        temporadas = {
            str(t["season_number"]): t.get("episode_count") or 0
            for t in det.get("seasons", [])
            if t.get("season_number")
        }
        prox = det.get("next_episode_to_air") or {}
        campos = {
            "name": det.get("name"),
            "poster_path": det.get("poster_path"),
            "vote_average": det.get("vote_average"),
            "total_episodios": sum(temporadas.values()),
            "temporadas_info": temporadas,
            "status_tmdb": det.get("status"),
            "generos": [g["name"] for g in det.get("genres", []) if g.get("name")],
            "proximo_ep": (
                {"temporada": prox.get("season_number"), "episodio": prox.get("episode_number"), "data": prox.get("air_date")}
                if prox.get("air_date")
                else {}
            ),
        }
        ult = det.get("last_episode_to_air") or {}
        if ult.get("id"):
            campos["ultimo_ep_id"] = ult["id"]
        duracoes = [d for d in det.get("episode_run_time") or [] if d]
        duracao = round(sum(duracoes) / len(duracoes)) if duracoes else ult.get("runtime")
        if duracao:
            campos["duracao_ep"] = duracao
        return campos

    def _carregar_detalhes_serie(self, serie: dict):
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        self._series_token += 1
        token = self._series_token
        sid = serie["id"]
        self._set_status_series("Carregando série...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                det = _api_get(
                    f"/tv/{sid}",
                    {"append_to_response": "credits,videos,watch/providers,content_ratings,recommendations"},
                )
                videos_pt = det.get("videos", {}).get("results", [])
                videos_en = []
                if not extrair_url_trailer(videos_pt):
                    try:
                        videos_en = _api_get(f"/tv/{sid}/videos", {"language": "en-US"}).get("results", [])
                    except Exception:
                        pass
                det["_trailer"] = extrair_url_trailer(videos_pt, videos_en)
                if token != self._series_token:
                    return
                self._serie_atual = {
                    **serie,
                    **{
                        k: det[k]
                        for k in ("name", "original_name", "first_air_date", "vote_average", "poster_path", "overview")
                        if det.get(k) is not None
                    },
                }
                self._serie_detalhes = det
                if obter_serie(sid):
                    acompanhar_serie(self._serie_atual, **self._campos_serie_tmdb(det))
                self._reconstruir_serie_detalhe_ui()
                self._show_view("serie_detalhe")
                self._set_status_series("")
            except Exception as e:
                if token == self._series_token:
                    self._set_status_series("")
                    self._tratar_erro(e, "Erro ao carregar a série.")

        self.page.run_thread(_exec)

    def _voltar_series(self):
        self._show_view("series")
        if self._aba_series == "minhas":
            self._mostrar_minhas_series()
        else:
            self._mostrar_series(*self._series_lista_atual)

    def _atualizar_btn_seguir(self):
        seguindo = obter_serie(self._serie_atual["id"]) is not None
        btn = self._btn_seguir_serie
        btn.bgcolor = COR_FAVORITO if seguindo else COR_BORDA
        btn.color = "white" if seguindo else COR_TEXTO
        if isinstance(btn.content, ft.Text):
            btn.content.value = "♥ Acompanhando" if seguindo else "♡ Acompanhar"
            btn.content.color = "white" if seguindo else COR_TEXTO

    def _alternar_seguir_serie(self):
        serie = self._serie_atual
        salva = obter_serie(serie["id"])
        nome = serie.get("name", "")
        if not salva:
            acompanhar_serie(serie, **self._campos_serie_tmdb(self._serie_detalhes))
            self._notificar(f"❤️ {nome} está em Minhas Séries. Te aviso quando sair episódio novo!", COR_BOTAO)
            self._atualizar_btn_seguir()
            self.page.update()
            return

        def _parar(e=None):
            if e is not None:
                self.page.pop_dialog()
            remover_serie(serie["id"])
            self._notificar(f"Você parou de acompanhar {nome}.", COR_BORDA)
            self._reconstruir_serie_detalhe_ui()

        vistos = contar_episodios_vistos(salva)
        if not vistos:
            _parar()
            return
        self._abrir_dialogo(
            "Parar de acompanhar?",
            ft.Text(
                f"Os {vistos} episódio(s) que você marcou em {nome} serão apagados.", color=COR_TEXTO, size=13
            ),
            acoes=[
                ft.Button(content="Parar", bgcolor="#e11d48", color="white", on_click=_parar),
            ],
            fechar="Cancelar",
        )

    def _reconstruir_serie_detalhe_ui(self):
        serie, det = self._serie_atual, self._serie_detalhes
        if not serie or not det:
            return
        self._temporadas_ui = {}
        trailer = det.get("_trailer")

        self._btn_seguir_serie = self._pill_btn("♡ Acompanhar", COR_BORDA, height=34, on_click=lambda e: self._alternar_seguir_serie())
        self._atualizar_btn_seguir()
        barra_topo = ft.Row(
            scroll=ft.ScrollMode.AUTO,
            wrap=False,
            spacing=6,
            controls=[
                self._pill_btn("← Voltar", COR_CARD, color="white", height=34, on_click=lambda e: self._voltar_series()),
                self._btn_seguir_serie,
                self._pill_btn(
                    "▶ Trailer" if trailer else "Sem Trailer",
                    "#e11d48" if trailer else COR_BORDA,
                    color="white" if trailer else COR_TEXTO_FRACO,
                    height=34,
                    disabled=not trailer,
                    url=trailer or None,
                ),
            ],
        )

        poster_ctrl = self._poster_grande(src_imagem(serie["poster_path"], POSTER_BASE) if serie.get("poster_path") else None)

        # A classificação de séries vem em outro formato: reaproveita o extrator dos filmes
        cert_txt, cert_cor = extrair_classificacao_br(
            {
                "results": [
                    {"iso_3166_1": r.get("iso_3166_1"), "release_dates": [{"certification": r.get("rating")}]}
                    for r in (det.get("content_ratings") or {}).get("results", [])
                ]
            }
        )
        chips = [
            ft.Text(f"★ {det.get('vote_average', 0):.1f}", size=22, weight=ft.FontWeight.BOLD, color="#f0c040"),
            ft.Text("/10", size=13, color=COR_TEXTO_FRACO),
        ]
        if cert_txt:
            chips.append(self._selo(cert_txt, "white", cert_cor))
        chips.extend(self._selo(g["name"], COR_DESTAQUE) for g in det.get("genres", [])[:4] if g.get("name"))

        status_pt = {
            "Returning Series": "Em exibição",
            "Ended": "Finalizada",
            "Canceled": "Cancelada",
            "In Production": "Em produção",
            "Planned": "Planejada",
            "Pilot": "Piloto",
        }.get(det.get("status"), det.get("status") or "—")
        temporadas = [t for t in det.get("seasons", []) if t.get("season_number")]
        n_eps = sum(t.get("episode_count") or 0 for t in temporadas)
        anos = (det.get("first_air_date") or "")[:4] or "—"
        if det.get("status") in ("Ended", "Canceled") and det.get("last_air_date"):
            anos += f"–{det['last_air_date'][:4]}"
        criadores = ", ".join(c["name"] for c in det.get("created_by", [])[:2] if c.get("name"))
        canal = ", ".join(n["name"] for n in det.get("networks", [])[:2] if n.get("name"))
        streaming_txt, streaming_link = extrair_onde_assistir_br(det.get("watch/providers"))
        elenco = [c for c in (det.get("credits") or {}).get("cast", [])[:5] if c.get("name")]

        info = [
            ft.Text(f"{anos}  •  {len(temporadas)} temporada(s)  •  {n_eps} episódios  •  {status_pt}", color=COR_TEXTO, size=13, weight=ft.FontWeight.BOLD),
        ]
        if criadores:
            info.append(ft.Text(f"Criação: {criadores}", color=COR_TEXTO_FRACO, size=12))
        if canal:
            info.append(ft.Text(f"Canal: {canal}", color=COR_TEXTO_FRACO, size=12))
        if elenco:
            info.append(
                ft.Row(
                    wrap=True,
                    spacing=6,
                    run_spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[ft.Text("Elenco:", color=COR_TEXTO_FRACO, size=12), *(self._pill_pessoa(c) for c in elenco)],
                )
            )
        info.append(
            ft.Container(
                on_click=(lambda e: self.page.run_task(self._abrir_url, streaming_link)) if streaming_link else None,
                content=ft.Text(
                    f"Streaming: {streaming_txt}",
                    color="#4ade80" if streaming_link else COR_TEXTO_FRACO,
                    size=13,
                    weight=ft.FontWeight.BOLD,
                ),
            )
        )
        no_meu = self._texto_no_meu_streaming(det.get("watch/providers"))
        if no_meu:
            info.append(no_meu)
        prox = det.get("next_episode_to_air") or {}
        if prox.get("air_date"):
            info.append(
                ft.Text(
                    f"🆕 Próximo episódio: T{prox.get('season_number')}E{prox.get('episode_number')} "
                    f"em {formatar_data_br(prox['air_date'])}",
                    color="#facc15",
                    size=13,
                    weight=ft.FontWeight.BOLD,
                )
            )

        self._lbl_progresso_serie = ft.Text("", color=COR_TEXTO, size=13, weight=ft.FontWeight.BOLD)
        self._barra_progresso_serie = ft.ProgressBar(value=0, color=COR_BOTAO, bgcolor=COR_BORDA, bar_height=6)
        self._atualizar_progresso_serie()

        recomendadas = (det.get("recommendations") or {}).get("results", [])[:6]
        chips_rec = [
            self._chip_relacionado(rec.get("name"), rec.get("vote_average"), lambda e, r=rec: self._carregar_detalhes_serie(r))
            for rec in recomendadas
        ]

        col_direita = ft.Column(
            spacing=8,
            controls=[
                ft.Text(serie.get("name", ""), size=20, weight=ft.FontWeight.BOLD, color="white"),
                ft.Text(det.get("original_name", ""), size=12, color=COR_TEXTO_FRACO),
                ft.Row(wrap=True, spacing=6, run_spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=chips),
                *info,
                _card(
                    padding=12,
                    content=ft.Column(spacing=6, controls=[self._lbl_progresso_serie, self._barra_progresso_serie]),
                ),
                ft.Text("Sinopse", color=COR_TEXTO_FRACO, weight=ft.FontWeight.BOLD, size=14),
                _card(
                    padding=12,
                    content=ft.Text(
                        (det.get("overview") or "").strip() or "Sinopse não disponível.", color=COR_TEXTO, size=13, selectable=True
                    ),
                ),
                ft.Text("Temporadas (toque para ver os episódios)", color=COR_TEXTO_FRACO, weight=ft.FontWeight.BOLD, size=14),
                *(self._criar_card_temporada(t) for t in temporadas),
                ft.Text(
                    f"Séries Parecidas ({len(chips_rec)})" if chips_rec else "Séries Parecidas (nenhuma encontrada)",
                    color=COR_TEXTO_FRACO,
                    weight=ft.FontWeight.BOLD,
                    size=14,
                ),
                ft.Row(wrap=True, spacing=8, run_spacing=8, controls=chips_rec),
            ],
        )

        self.serie_detalhe_scroll.controls = [
            barra_topo,
            ft.ResponsiveRow(
                spacing=20,
                run_spacing=16,
                controls=[
                    ft.Container(col={"xs": 12, "md": 4}, alignment=ft.Alignment.TOP_CENTER, content=poster_ctrl),
                    ft.Container(col={"xs": 12, "md": 8}, content=col_direita),
                ],
            ),
        ]
        try:
            self.page.update()
        except Exception:
            pass

    def _atualizar_progresso_serie(self):
        salva = obter_serie(self._serie_atual["id"])
        total = sum(t.get("episode_count") or 0 for t in self._serie_detalhes.get("seasons", []) if t.get("season_number"))
        if not salva:
            self._lbl_progresso_serie.value = "📺 Marque os episódios que você já viu nas temporadas abaixo."
            self._barra_progresso_serie.value = 0
            return
        vistos = contar_episodios_vistos(salva)
        if total and vistos >= total:
            texto = f"✅ Você viu todos os {total} episódios!"
        elif vistos:
            texto = f"▶ Você viu {vistos} de {total} episódios ({vistos * 100 // max(total, 1)}%)"
            prox = proximo_episodio_para_ver(salva)
            if prox:
                texto += f"  •  Continuar: T{prox[0]}E{prox[1]}"
        else:
            texto = "♡ Na sua lista. Marque os episódios conforme for assistindo."
        self._lbl_progresso_serie.value = texto
        self._barra_progresso_serie.value = min(vistos / total, 1) if total else 0

    def _criar_card_temporada(self, temporada: dict):
        n = temporada["season_number"]
        total = temporada.get("episode_count") or 0
        ano = (temporada.get("air_date") or "")[:4]
        lbl_contagem = ft.Text("", size=12, weight=ft.FontWeight.BOLD)
        icone = ft.Icon(ft.Icons.EXPAND_MORE, color=COR_TEXTO_FRACO, size=22)
        corpo = ft.Column(spacing=2)
        area = ft.Container(visible=False, padding=ft.Padding.only(left=4, right=8, bottom=8), content=corpo)
        self._temporadas_ui[n] = {
            "lbl": lbl_contagem,
            "icone": icone,
            "corpo": corpo,
            "area": area,
            "total": total,
            "checks": {},
            "lancados": [],
            "carregado": False,
        }
        self._atualizar_contagem_temporada(n)
        return _card(
            content=ft.Column(
                spacing=0,
                controls=[
                    ft.Container(
                        ink=True,
                        border_radius=10,
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        on_click=lambda e: self._alternar_temporada(n),
                        content=ft.Row(
                            spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Column(
                                    expand=True,
                                    spacing=1,
                                    controls=[
                                        ft.Text(temporada.get("name") or f"Temporada {n}", color="white", size=14, weight=ft.FontWeight.BOLD),
                                        ft.Text(
                                            "  •  ".join(x for x in (ano, f"{total} episódios") if x),
                                            color=COR_TEXTO_FRACO,
                                            size=11,
                                        ),
                                    ],
                                ),
                                lbl_contagem,
                                icone,
                            ],
                        ),
                    ),
                    area,
                ],
            ),
        )

    def _atualizar_contagem_temporada(self, n: int):
        ui = self._temporadas_ui.get(n)
        if not ui:
            return
        salva = obter_serie(self._serie_atual["id"]) or {}
        vistos = len((salva.get("episodios_vistos") or {}).get(str(n), []))
        total = ui["total"]
        completa = total and vistos >= total
        ui["lbl"].value = f"{'✓ ' if completa else ''}{vistos}/{total}"
        ui["lbl"].color = "#4ade80" if completa else (COR_DESTAQUE if vistos else COR_TEXTO_FRACO)

    def _alternar_temporada(self, n: int):
        ui = self._temporadas_ui.get(n)
        if not ui:
            return
        ui["area"].visible = not ui["area"].visible
        ui["icone"].icon = ft.Icons.EXPAND_LESS if ui["area"].visible else ft.Icons.EXPAND_MORE
        if ui["area"].visible and not ui["carregado"]:
            ui["corpo"].controls = [
                ft.Row(
                    spacing=8,
                    controls=[
                        ft.ProgressRing(width=16, height=16, stroke_width=2, color=COR_DESTAQUE),
                        ft.Text("Carregando episódios...", color=COR_TEXTO_FRACO, size=12),
                    ],
                )
            ]
            self.page.run_thread(self._carregar_temporada_bg, self._serie_atual["id"], n)
        self.page.update()

    def _carregar_temporada_bg(self, sid: int, n: int):
        try:
            if (sid, n) not in self._temporadas_cache:
                self._temporadas_cache[(sid, n)] = _api_get(f"/tv/{sid}/season/{n}").get("episodes", [])
            episodios = self._temporadas_cache[(sid, n)]
        except Exception:
            episodios = None
        ui = self._temporadas_ui.get(n)
        if not ui or not self._serie_atual or self._serie_atual["id"] != sid:
            return
        if episodios is None:
            ui["corpo"].controls = [ft.Text("Não foi possível carregar os episódios. Toque de novo para tentar.", color=COR_FAVORITO, size=12)]
            ui["area"].visible = False
            ui["icone"].icon = ft.Icons.EXPAND_MORE
        else:
            self._montar_episodios(n, episodios)
        self.page.update()

    def _montar_episodios(self, n: int, episodios: list):
        ui = self._temporadas_ui[n]
        salva = obter_serie(self._serie_atual["id"]) or {}
        vistos = set((salva.get("episodios_vistos") or {}).get(str(n), []))
        hoje = date.today().isoformat()
        ui["checks"] = {}
        ui["lancados"] = []
        linhas = []
        for ep in episodios:
            num = ep.get("episode_number")
            if num is None:
                continue
            exibicao = ep.get("air_date") or ""
            lancado = bool(exibicao) and exibicao <= hoje
            if lancado:
                ui["lancados"].append(num)
            chk = ft.Checkbox(
                value=num in vistos,
                disabled=not lancado,
                active_color=COR_BOTAO,
                on_change=lambda e, en=num: self._on_check_episodio(n, en, bool(e.control.value)),
            )
            ui["checks"][num] = chk
            detalhes_ep = []
            if exibicao:
                detalhes_ep.append(formatar_data_br(exibicao) if lancado else f"📅 Estreia {formatar_data_br(exibicao)}")
            if ep.get("runtime"):
                detalhes_ep.append(f"{ep['runtime']} min")
            if lancado and ep.get("vote_average"):
                detalhes_ep.append(f"★ {ep['vote_average']:.1f}")
            linhas.append(
                ft.Row(
                    spacing=2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        chk,
                        ft.Column(
                            expand=True,
                            spacing=0,
                            controls=[
                                ft.Text(
                                    f"E{num} · {ep.get('name') or 'Episódio'}",
                                    color="white" if lancado else COR_TEXTO_FRACO,
                                    size=13,
                                    max_lines=2,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text("  •  ".join(detalhes_ep), color=COR_TEXTO_FRACO, size=11),
                            ],
                        ),
                    ],
                )
            )
        if not linhas:
            ui["corpo"].controls = [ft.Text("Nenhum episódio cadastrado ainda.", color=COR_TEXTO_FRACO, size=12)]
        else:
            acoes = ft.Row(
                wrap=True,
                spacing=6,
                run_spacing=6,
                controls=[
                    self._pill_btn("✓ Marcar todos", COR_BOTAO, height=28, on_click=lambda e: self._marcar_temporada(n, True)),
                    self._pill_btn("Desmarcar", COR_BORDA, color=COR_TEXTO, height=28, on_click=lambda e: self._marcar_temporada(n, False)),
                ],
            )
            ui["corpo"].controls = [acoes, *linhas]
        ui["carregado"] = True

    def _garantir_serie_salva(self):
        """Ao marcar o primeiro episódio, a série entra em Minhas Séries com os dados do TMDB."""
        if obter_serie(self._serie_atual["id"]) is None:
            acompanhar_serie(self._serie_atual, **self._campos_serie_tmdb(self._serie_detalhes))
            self._notificar(f"❤️ {self._serie_atual.get('name', '')} entrou em Minhas Séries!", COR_BOTAO)

    def _apos_marcar(self, n: int):
        self._atualizar_contagem_temporada(n)
        self._atualizar_progresso_serie()
        self._atualizar_btn_seguir()
        self.page.update()

    def _on_check_episodio(self, n: int, ep: int, visto: bool):
        self._garantir_serie_salva()
        marcar_episodios(self._serie_atual, n, [ep], visto)
        self._apos_marcar(n)

    def _marcar_temporada(self, n: int, visto: bool):
        ui = self._temporadas_ui.get(n)
        if not ui or not ui["lancados"]:
            return
        self._garantir_serie_salva()
        marcar_episodios(self._serie_atual, n, ui["lancados"], visto)
        for num in ui["lancados"]:
            ui["checks"][num].value = visto
        self._apos_marcar(n)

    # --- Página do ator / diretor ---

    def _build_pessoa_view(self):
        self.pessoa_scroll = ft.ListView(expand=True, spacing=10, padding=ft.Padding.only(top=8, bottom=16))
        self.pessoa_view = ft.Column(expand=True, spacing=0, controls=[self.pessoa_scroll])

    def _abrir_pessoa(self, pessoa: dict):
        if not pessoa or not pessoa.get("id"):
            return
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        if self.current_view != "pessoa":
            self._pessoa_origem = (self.current_view, self.filme_atual)
        pid = pessoa["id"]
        self._notificar(f"🎭 Abrindo {pessoa.get('name', 'pessoa')}...", COR_DESTAQUE)

        def _exec():
            try:
                det = _api_get(f"/person/{pid}", {"append_to_response": "movie_credits,tv_credits"})
                if not (det.get("biography") or "").strip():
                    try:
                        det["biography"] = _api_get(f"/person/{pid}", {"language": "en-US"}).get("biography", "")
                    except Exception:
                        pass
                self._pessoa_atual = det
                self._reconstruir_pessoa_ui()
                self._show_view("pessoa")
            except Exception as e:
                self._tratar_erro(e, "Erro ao carregar a pessoa.")

        self.page.run_thread(_exec)

    def _voltar_pessoa(self):
        view, filme_origem = getattr(self, "_pessoa_origem", ("lista", None))
        if view == "detalhe" and filme_origem is not None:
            if self.filme_atual is filme_origem:
                self._show_view("detalhe")
            else:
                # Sai da página antes de recarregar, senão o detalhe "voltaria" para a pessoa de novo
                self.current_view = "lista"
                self._carregar_detalhes(filme_origem)
        elif view == "favoritos":
            self._show_favoritos()
        elif view in ("serie_detalhe", "series"):
            self._show_view(view)
        else:
            self.page.navigation_bar.selected_index = 0
            self._show_view("lista")

    def _reconstruir_pessoa_ui(self):
        det = self._pessoa_atual
        nome = det.get("name", "")
        cargo = {
            "Acting": "Atuação",
            "Directing": "Direção",
            "Writing": "Roteiro",
            "Production": "Produção",
            "Sound": "Trilha sonora",
            "Camera": "Fotografia",
            "Editing": "Montagem",
        }.get(det.get("known_for_department"), det.get("known_for_department") or "")

        info = []
        nasc = det.get("birthday")
        if nasc:
            try:
                fim = date.fromisoformat(det.get("deathday") or date.today().isoformat())
                d_nasc = date.fromisoformat(nasc)
                idade = fim.year - d_nasc.year - ((fim.month, fim.day) < (d_nasc.month, d_nasc.day))
                txt = f"🎂 {formatar_data_br(nasc)} ({idade} anos)"
                if det.get("deathday"):
                    txt += f"  •  ✝ {formatar_data_br(det['deathday'])}"
                info.append(txt)
            except ValueError:
                pass
        if det.get("place_of_birth"):
            info.append(f"📍 {det['place_of_birth']}")

        # Filmografia: atuação + direção, sem repetir o mesmo filme
        creditos = det.get("movie_credits") or {}
        filmes = {}
        for c in (creditos.get("cast") or []) + [c for c in (creditos.get("crew") or []) if c.get("job") == "Director"]:
            if c.get("id") and c.get("title") and c["id"] not in filmes:
                filmes[c["id"]] = c
        filmografia = sorted(filmes.values(), key=lambda f: f.get("popularity", 0), reverse=True)
        lancados = [f for f in filmografia if (f.get("release_date") or "9999") <= date.today().isoformat()]
        ids_vistos = {f.get("id") for f in carregar_favoritos() if f.get("assistido")}
        vistos = sum(1 for f in lancados if f["id"] in ids_vistos)

        series_cred = {}
        for c in ((det.get("tv_credits") or {}).get("cast") or []) + ((det.get("tv_credits") or {}).get("crew") or []):
            if c.get("id") and c.get("name") and c["id"] not in series_cred and c.get("episode_count", 2) > 1:
                series_cred[c["id"]] = c
        series_top = sorted(series_cred.values(), key=lambda s: s.get("popularity", 0), reverse=True)[:8]

        bio = (det.get("biography") or "").strip() or "Biografia não disponível."
        bio_txt = ft.Text(bio if len(bio) <= 420 else bio[:420].rsplit(" ", 1)[0] + "…", color=COR_TEXTO, size=13, selectable=True)
        btn_bio = ft.TextButton(content="Ler mais", visible=len(bio) > 420)

        def _bio_completa(e):
            bio_txt.value = bio
            btn_bio.visible = False
            self.page.update()

        btn_bio.on_click = _bio_completa

        foto = (
            ft.Image(src=src_imagem(det["profile_path"]), width=120, height=180, fit=ft.BoxFit.COVER, border_radius=12)
            if det.get("profile_path")
            else _card(width=120, height=180, border_radius=12, alignment=ft.Alignment.CENTER, content=ft.Text("🎭", size=40))
        )

        controles = [
            ft.Row(
                scroll=ft.ScrollMode.AUTO,
                spacing=6,
                controls=[
                    self._pill_btn("← Voltar", COR_CARD, color="white", height=34, on_click=lambda e: self._voltar_pessoa()),
                    self._pill_btn(
                        "🔎 Buscar todos os filmes",
                        COR_BORDA,
                        color=COR_TEXTO,
                        height=34,
                        on_click=lambda e: self._buscar_por_nome_pessoa(nome),
                    ),
                ],
            ),
            ft.Row(
                spacing=14,
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[
                    foto,
                    ft.Column(
                        expand=True,
                        spacing=4,
                        controls=[
                            ft.Text(nome, size=20, weight=ft.FontWeight.BOLD, color="white"),
                            ft.Text(cargo, size=13, color=COR_DESTAQUE, weight=ft.FontWeight.BOLD),
                            *(ft.Text(t, size=12, color=COR_TEXTO_FRACO) for t in info),
                            ft.Text(
                                f"🎬 Você viu {vistos} de {len(lancados)} filmes",
                                size=13,
                                color="#4ade80" if vistos else COR_TEXTO,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.ProgressBar(value=vistos / len(lancados) if lancados else 0, color=COR_BOTAO, bgcolor=COR_BORDA, bar_height=5),
                        ],
                    ),
                ],
            ),
            _card(padding=12, content=ft.Column(spacing=0, controls=[bio_txt, btn_bio])),
        ]
        if series_top:
            controles.append(ft.Text("📺 Séries", color=COR_TEXTO_FRACO, weight=ft.FontWeight.BOLD, size=14))
            controles.append(
                ft.Row(
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                    controls=[
                        self._chip_relacionado(s.get("name"), s.get("vote_average"), lambda e, x=s: self._carregar_detalhes_serie(x))
                        for s in series_top
                    ],
                )
            )
        controles.append(ft.Text(f"🎬 Filmes ({len(filmografia)})", color=COR_TEXTO_FRACO, weight=ft.FontWeight.BOLD, size=14))
        controles.extend(self._criar_card_filme(f, i) for i, f in enumerate(filmografia[:40], 1))
        self.pessoa_scroll.controls = controles

    # --- Card da crítica ---

    def _gerar_card_critica(self):
        filme = self.filme_atual
        if not filme or not HAS_PIL:
            return
        dados = {**filme, **(_obter_fav(filme.get("id")) or {})}
        poster_baixo = self.poster_bytes_atual
        slug = re.sub(r"[^\w\-]+", "_", dados.get("title", "filme")).strip("_")[:40] or "filme"
        self._notificar("📝 Montando o card da sua crítica...", COR_DESTAQUE)

        def _exec():
            try:
                pbytes = baixar_imagem(dados.get("poster_path"), POSTER_HD) or poster_baixo
                img = gerar_critica_png(dados, pbytes)
                self._exibir_preview_imagem(
                    titulo="📝 Sua Crítica está Pronta!",
                    img_pil=img,
                    png_bytes=imagem_png(img),
                    nome_arquivo=f"critica_{slug}_{datetime.now():%Y%m%d}.png",
                )
            except Exception as e:
                self._tratar_erro(e, "Não foi possível gerar o card da crítica.")

        self.page.run_thread(_exec)

    # --- Minhas Listas (as etiquetas viram listas) ---

    def _abrir_dialog_listas_filme(self):
        filme = self.filme_atual
        if not filme:
            return
        atuais = set(obter_campo_favorito(filme.get("id"), "etiquetas", []) or [])
        checks = [ft.Checkbox(label=t, value=t in atuais, active_color=COR_BOTAO) for t in obter_todas_etiquetas()]
        campo_nova = ft.TextField(label="Nova lista", hint_text="Ex: Terror de outubro", bgcolor=COR_BG, color="white", text_size=13)

        def _salvar(e):
            escolhidas = [c.label for c in checks if c.value]
            nova = (campo_nova.value or "").strip()
            if nova:
                escolhidas.append(nova)
            atualizar_favorito(filme.get("id"), filme, etiquetas=escolhidas)
            self.page.pop_dialog()
            self._notificar(
                f"📚 Em {len(escolhidas)} lista(s)" if escolhidas else "Removido de todas as listas", COR_BOTAO
            )
            self._reconstruir_detalhe_ui()

        self._abrir_dialogo(
            f"📚 Listas de {filme.get('title', '')}",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=4,
                controls=[
                    *(checks or [ft.Text("Você ainda não tem listas. Crie a primeira abaixo:", color=COR_TEXTO_FRACO, size=12)]),
                    campo_nova,
                    ft.Text("Colocar numa lista também adiciona o filme em Meus Filmes.", color=COR_TEXTO_FRACO, size=11),
                ],
            ),
            acoes=[ft.Button(content="Salvar", bgcolor=COR_BOTAO, color="white", on_click=_salvar)],
            fechar="Cancelar",
        )

    def _abrir_minhas_listas(self):
        favoritos = carregar_favoritos()
        listas = obter_todas_etiquetas()

        def _abrir(tag):
            def _h(e):
                self.page.pop_dialog()
                self.etiqueta_fav_dropdown.value = tag
                self.fav_filtros_container.visible = True
                self._show_favoritos()
            return _h

        def _card_lista(tag, filmes):
            def _h(e):
                self.page.pop_dialog()
                base = sorted(
                    filmes,
                    key=lambda f: (f.get("nota_pessoal") is not None, f.get("nota_pessoal") or 0, f.get("vote_average", 0)),
                    reverse=True,
                )[:4]
                vistos = sum(1 for f in filmes if f.get("assistido"))
                self._gerar_vitrine_bg(
                    base,
                    tag.upper(),
                    f"Minha lista  •  {len(filmes)} filme(s)",
                    f"★ {vistos} DE {len(filmes)} JÁ ASSISTIDOS   •   TMDB BUSCADOR",
                    f"lista_{re.sub(r'[^\w]+', '_', tag)[:30]}.png",
                    f"📚 Card da lista {tag}",
                )
            return _h

        def _renomear(tag):
            def _h(e):
                campo = ft.TextField(value=tag, label="Novo nome", bgcolor=COR_BG, color="white", autofocus=True)

                def _ok(ev):
                    novo = (campo.value or "").strip()
                    self.page.pop_dialog()
                    if novo and novo != tag:
                        renomear_etiqueta(tag, novo)
                        self._notificar(f"✏️ Lista renomeada para {novo}", COR_BOTAO)
                    self._abrir_minhas_listas()

                self.page.pop_dialog()
                self._abrir_dialogo(
                    "✏️ Renomear lista",
                    campo,
                    acoes=[ft.Button(content="Salvar", bgcolor=COR_BOTAO, color="white", on_click=_ok)],
                    fechar="Cancelar",
                )
            return _h

        def _apagar(tag, n):
            def _h(e):
                def _ok(ev):
                    self.page.pop_dialog()
                    renomear_etiqueta(tag, None)
                    self._notificar(f"🗑️ Lista {tag} apagada (os filmes continuam em Meus Filmes)", COR_BORDA)
                    self._abrir_minhas_listas()

                self.page.pop_dialog()
                self._abrir_dialogo(
                    "Apagar lista?",
                    ft.Text(f"A lista {tag} sai dos seus {n} filme(s). Os filmes continuam em Meus Filmes.", color=COR_TEXTO, size=13),
                    acoes=[ft.Button(content="Apagar", bgcolor="#e11d48", color="white", on_click=_ok)],
                    fechar="Cancelar",
                )
            return _h

        linhas = []
        for tag in listas:
            filmes = [f for f in favoritos if tag in (f.get("etiquetas") or [])]
            vistos = sum(1 for f in filmes if f.get("assistido"))
            capas = [self._miniatura(f.get("poster_path")) for f in filmes[:3]]
            for c in capas:
                c.width, c.height = 30, 45
            linhas.append(
                _card(
                    bgcolor=COR_BG,
                    padding=ft.Padding.only(left=8, right=2, top=6, bottom=6),
                    ink=True,
                    on_click=_abrir(tag),
                    content=ft.Column(
                        spacing=0,
                        controls=[
                            ft.Row(
                                spacing=6,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Row(spacing=2, controls=capas),
                                    ft.Column(
                                        expand=True,
                                        spacing=1,
                                        controls=[
                                            ft.Text(tag, color="white", size=13, weight=ft.FontWeight.BOLD, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                            ft.Text(f"{len(filmes)} filme(s)  •  {vistos} visto(s)", color=COR_TEXTO_FRACO, size=11),
                                        ],
                                    ),
                                ],
                            ),
                            # Ações numa linha própria: no celular, 3 ícones ao lado do nome espremiam o texto
                            ft.Row(
                                alignment=ft.MainAxisAlignment.END,
                                spacing=0,
                                controls=[
                                    ft.IconButton(icon=ft.Icons.IMAGE_OUTLINED, icon_size=18, icon_color=COR_DESTAQUE, tooltip="Card para o Status", on_click=_card_lista(tag, filmes)),
                                    ft.IconButton(icon=ft.Icons.EDIT_OUTLINED, icon_size=18, icon_color=COR_TEXTO_FRACO, tooltip="Renomear", on_click=_renomear(tag)),
                                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=COR_TEXTO_FRACO, tooltip="Apagar", on_click=_apagar(tag, len(filmes))),
                                ],
                            ),
                        ],
                    ),
                )
            )
        self._abrir_dialogo(
            "📚 Minhas Listas",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
                controls=linhas
                or [
                    ft.Text(
                        "Você ainda não tem listas. Abra um filme e toque em 📚 Listas para criar a primeira "
                        "(ex: Terror de outubro, Ver com a família).",
                        color=COR_TEXTO_FRACO,
                        size=12,
                    )
                ],
            ),
        )

    # --- Meus Streamings ---

    def _abrir_meus_streamings(self, depois=None):
        meus = meus_streamings()
        checks = [ft.Checkbox(label=nome, value=pid in meus, active_color=COR_BOTAO, data=pid) for pid, nome, _ in STREAMINGS_BR]

        def _salvar(e):
            salvar_meus_streamings([c.data for c in checks if c.value])
            self.page.pop_dialog()
            self._notificar("📡 Streamings salvos!", COR_BOTAO)
            if self.current_view == "detalhe":
                self._reconstruir_detalhe_ui()
            if depois:
                depois()

        self._abrir_dialogo(
            "📡 Quais streamings você assina?",
            ft.Column(
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=2,
                controls=[
                    ft.Text("O app destaca o que dá para ver neles e monta a lista 📺 Assistir Agora.", color=COR_TEXTO_FRACO, size=11),
                    *checks,
                ],
            ),
            acoes=[ft.Button(content="Salvar", bgcolor=COR_BOTAO, color="white", on_click=_salvar)],
            fechar="Cancelar",
        )

    def _texto_no_meu_streaming(self, watch_data):
        """'✅ Está no seu Netflix!' quando o título está em algum streaming que a pessoa assina."""
        meus = meus_streamings()
        nomes = [nome for pid, nome in provedores_assinatura_br_ids(watch_data).items() if pid in meus]
        if not nomes:
            return None
        return ft.Text(f"✅ Está no seu {', '.join(nomes[:2])}!", color="#4ade80", size=13, weight=ft.FontWeight.BOLD)

    def _abrir_assistir_agora(self):
        meus = meus_streamings()
        if not meus:
            self._abrir_meus_streamings(depois=self._abrir_assistir_agora)
            return
        if not api_key():
            self._abrir_dialog_api_key(obrigatorio=False)
            return
        filmes = [f for f in carregar_favoritos() if not f.get("assistido")][:60]
        series = [s for s in carregar_series() if not (s.get("total_episodios") and contar_episodios_vistos(s) >= s["total_episodios"])][:30]
        self._notificar(f"📺 Procurando nos seus streamings ({len(filmes) + len(series)} títulos)...", COR_DESTAQUE)

        def _exec():
            achados = []
            for tipo, itens in (("movie", filmes), ("tv", series)):
                for item in itens:
                    try:
                        wp = _api_get(f"/{tipo}/{item['id']}/watch/providers")
                    except Exception:
                        continue
                    nomes = [n for pid, n in provedores_assinatura_br_ids(wp).items() if pid in meus]
                    if nomes:
                        achados.append((tipo, item, nomes))

            def _abrir(tipo, item):
                def _h(e):
                    self.page.pop_dialog()
                    if tipo == "tv":
                        self._carregar_detalhes_serie(item)
                    else:
                        self._carregar_detalhes(item, de_favoritos=True)
                return _h

            linhas = [
                self._linha_lista_dialogo(
                    f"{'📺' if tipo == 'tv' else '🎬'} {item.get('title') or item.get('name') or ''}",
                    "No seu " + ", ".join(nomes[:2]),
                    on_abrir=_abrir(tipo, item),
                )
                for tipo, item, nomes in achados
            ]
            self._abrir_dialogo(
                f"📺 Assistir Agora ({len(achados)})",
                ft.Column(
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=8,
                    controls=linhas
                    or [
                        ft.Text(
                            "Nada da sua lista Quero Ver está nos seus streamings agora. "
                            "Os 🔔 Lembretes avisam quando algo chegar.",
                            color=COR_TEXTO_FRACO,
                            size=12,
                        )
                    ],
                ),
                acoes=[ft.TextButton(content="📡 Meus streamings", on_click=lambda e: (self.page.pop_dialog(), self._abrir_meus_streamings()))],
            )

        self.page.run_thread(_exec)

    def _gerar_vitrine_bg(self, base, titulo_card, subtitulo, rodape_txt, nome_arquivo, titulo_preview):
        """Baixa os pôsteres e gera o card 2x2 (gerar_vitrine_png) em segundo plano, com prévia ao final."""
        self._set_status("📸 Montando seu card pro Status...", COR_DESTAQUE, carregando=True)

        def _exec():
            try:
                itens = [(f, baixar_imagem(f.get("poster_path"))) for f in base]
                img = gerar_vitrine_png(titulo_card, subtitulo, itens, rodape_txt)
                self._set_status("📸 Card do Status pronto!", COR_BOTAO)
                self._exibir_preview_imagem(titulo=titulo_preview, img_pil=img, png_bytes=imagem_png(img), nome_arquivo=nome_arquivo)
            except Exception as e:
                self._tratar_erro(e, "Não foi possível gerar o card pro Status.")

        self.page.run_thread(_exec)

    def _tratar_erro(self, error, msg_padrao, token=None, usar_detail_token=False):
        if token is not None:
            atual = self._detail_token if usar_detail_token else self._search_token
            if atual != token:
                return
        if isinstance(error, requests.HTTPError):
            status = error.response.status_code if error.response is not None else 0
            if status in (401, 403):
                msg = "API Key inválida ou sem permissão."
            elif status == 429:
                msg = "Limite de requisições atingido. Tente novamente em instantes."
            else:
                msg = f"Erro HTTP {status}."
        elif isinstance(error, requests.RequestException):
            msg = msg_padrao
        else:
            msg = msg_padrao or f"Erro inesperado: {error}"

        self._notificar(msg, COR_FAVORITO)


def main(page: ft.Page):
    TMDBFletApp(page)


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
