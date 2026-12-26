# TMDB Buscador

App de filmes e séries em português, para **Android** e **Windows**. Você busca no
catálogo do [TMDB](https://www.themoviedb.org), vê onde assistir no Brasil, guarda o que já
viu e transforma tudo em estatísticas e cards para o Status.

Sem conta e sem servidor: suas listas ficam só no seu aparelho.

<p align="center">
  <img src="docs/tela-em-alta.jpg" width="30%" alt="Filmes em alta da semana">
  <img src="docs/tela-detalhe.jpg" width="30%" alt="Detalhes de um filme">
  <img src="docs/tela-favoritos.jpg" width="30%" alt="Lista de filmes, com notas e meta anual">
</p>

## O que tem

- **Explorar:** busca por filme ou pessoa, filtros por ano, nota, gênero e streaming, filmes em alta, em cartaz e próximas estreias no Brasil.
- **Detalhes:** trailer, elenco, direção, sinopse, bilheteria e onde assistir.
- **Meus Filmes:** favoritos, assistidos, sua nota, comentários, listas e meta anual.
- **Séries:** marque os episódios vistos e saiba qual é o próximo.
- **Cinema do Ano:** registre cada ida ao cinema e veja horas, gêneros, gastos e reprises. Viu o mesmo filme duas vezes? Conta duas vezes. A data pode ser completa, só o mês ou só o ano.
- **O que assistir:** sorteio, noite temática, maratona, mata-mata e comparação com a lista de um amigo.
- **Jogos:** quiz, bingo e conexão entre dois atores.
- **Sua jornada:** estatísticas, diário, passaporte de países, conquistas e economia.
- **Seus dados:** lembretes de estreia e backup.

### Cards para o Status

O app gera imagens prontas para postar: Cinema do Ano, Wrapped, Tier List, Batalha 1x1, ingresso e crítica.

<p align="center">
  <img src="docs/card-cinema.jpg" width="35%" alt="Card Meu 2026 no Cinema">
  <img src="docs/card-wrapped.jpg" width="35%" alt="Card Meu Cinema Wrapped">
</p>

<sub>As imagens desta página usam dados de exemplo.</sub>

## Para quem vai usar (Android)

1. Baixe o **tmdb-buscador.apk** na página de [Releases](https://github.com/GugaLand/tmdb-buscador/releases/latest).
2. Abra o arquivo no celular. Se o Android avisar, permita instalar apps dessa fonte.
3. Na primeira abertura, o app pede uma **chave da API do TMDB**. Ela é gratuita:
   - crie uma conta no [TMDB](https://www.themoviedb.org/signup);
   - em [Configurações → API](https://www.themoviedb.org/settings/api), peça uma chave;
   - copie a **Chave da API (v3 auth)** e cole no app.

Para trocar a chave depois, toque no ícone de chave no topo.

> Desinstalar o app apaga suas listas. Antes disso, faça um backup em **Favoritos → Ferramentas → Backup**.

## Desenvolvimento

Feito em Python com [Flet](https://flet.dev). Requisito: Python 3.10 ou mais novo.

```bat
git clone https://github.com/GugaLand/tmdb-buscador.git
cd tmdb-buscador
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

No Python 3.15, se o `pip` falhar no PyYAML, rode `set PYYAML_FORCE_LIBYAML=0` e tente de novo.

O app pede a chave ao abrir e a guarda no arquivo `.env`, na pasta do projeto:

```
TMDB_API_KEY=sua_chave
```

No PC, os dados (`favoritos.json`, `series.json`, `cinema.json`...) também ficam na pasta do
projeto. O `.gitignore` mantém tudo isso fora do Git.

| Pasta ou arquivo | O que é |
| --- | --- |
| `main.py` | o app inteiro: dados, API, cards e telas |
| `fonts/` | fontes dos cards (Noto Sans, licença OFL) |
| `tests/teste_app.py` | testes; precisam de internet, do `.env` e de um `favoritos.json` |
| `pyproject.toml` | configuração do APK |

### Gerar o APK

Precisa do Git e do Modo de Desenvolvedor do Windows ligado. O Flet baixa o Flutter, o Java e o
Android SDK na primeira vez.

O APK é assinado com o `assinatura-android.keystore`, que não vai para o Git. Para criar o seu:

```bat
keytool -genkeypair -keystore assinatura-android.keystore -alias androiddebugkey -storepass android -keypass android -keyalg RSA -validity 10000 -dname "CN=TMDB Buscador"
flet build apk --android-signing-key-store-password android
```

Saída: `build/apk/tmdb-buscador.apk`. Um APK novo só instala por cima do antigo se os dois
tiverem a mesma assinatura.

> **Atenção:** se houver um `.env` na pasta, a sua chave vai dentro do APK. Para distribuir, gere sem ele.

## Créditos

Dados e imagens do [TMDB](https://www.themoviedb.org). Este produto usa a API do TMDB, mas não é
endossado nem certificado pelo TMDB. Onde assistir: JustWatch, via TMDB.

Fontes dos cards: [Noto Sans](https://notofonts.github.io), sob a licença SIL OFL 1.1 (`fonts/OFL.txt`).
