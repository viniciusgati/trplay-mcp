# trplay-mcp

[![test](https://github.com/viniciusgati/trplay-mcp/actions/workflows/test.yml/badge.svg)](https://github.com/viniciusgati/trplay-mcp/actions/workflows/test.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Servidor **MCP (stdio)** para consultar traces `.trplay` do **TOTVS Protheus** (TDS Replay) com respostas compactas — feito para agentes de IA gastarem poucos tokens.

*An MCP stdio server to query TOTVS Protheus TDS Replay (`.trplay`) traces with token-efficient answers.*

Um trace de 22 MB vira ~5,5 milhões de tokens se for lido inteiro; aqui cada pergunta volta em ~1–2 KB (~100–200 tokens). O trace é lido uma vez, fica em memória e em cache; consulta quente responde em ~10 ms.

## O que ele responde

- **Variáveis em uma linha** do fonte (e o valor de cada uma).
- **Escopo completo** do frame naquele ponto (locais, parâmetros, private, static, SELF).
- **Pilha de chamadas** (quem chamou quem, em qual linha).
- **Histórico** de uma variável naquela linha (caso a linha rode várias vezes).
- **Busca** por um valor (ex.: onde apareceu o pedido `JB06675095`).
- **Resumo** do trace: fontes, funções, período, arquivos mais executados.

## Começando

Requisito: Python 3.10+ (só biblioteca padrão, nada para instalar).

```sh
git clone https://github.com/viniciusgati/trplay-mcp.git
cd trplay-mcp
```

### 1. Registre no seu cliente MCP

**OpenCode** (recomendado usar o CLI):

```sh
opencode mcp add trplay --global -- python3 /caminho/para/trplay-mcp/server.py
opencode mcp list     # deve mostrar: ✓ trplay connected
```

Ou no `opencode.jsonc`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "trplay": {
        "type": "local",
        "command": ["python3", "/caminho/para/trplay-mcp/server.py"]
      }
    }
  }
}
```

**Claude Code**:

```sh
claude mcp add trplay -- python3 /caminho/para/trplay-mcp/server.py
```

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "trplay": {
      "command": "python3",
      "args": ["/caminho/para/trplay-mcp/server.py"]
    }
  }
}
```

### 2. Teste sem trace real

O repo gera um `.trplay` sintético para você validar a instalação:

```sh
python3 tests/sample.py            # cria sample.trplay
python3 server.py --cli summary sample.trplay
python3 server.py --cli at sample.trplay TESTE.PRW 22
```

Saída do último comando:

```
#1/1 10:00:00:002 TESTE.PRW:22 fn=MINHAFUNC call=TESTE.PRW:20
touched:
CPEDIDO(C)=PED123
stack:
MINHAFUNC @ TESTE.PRW:20
```

### 3. Aponte para o seu trace

```sh
python3 server.py --cli summary /caminho/replay_20261209_094216_without_lib.zip
```

O `path` aceita `.trplay` **ou** `.zip`. Nome curto é resolvido em `TRPLAY_DIR` (default `~/Downloads`), então `replay_....zip` funciona sem caminho absoluto.

## Como perguntar (uso no dia a dia)

Você fala em português com o agente; ele escolhe a `action` sozinho. Exemplos:

| Você pergunta | O que o agente usa |
|---|---|
| "No `TESTE.PRW` linha 22, quais variáveis e valores?" | `at` (padrão) |
| "Mostre o escopo completo da linha 22." | `at mode=state` |
| "Essa linha rodou mais de uma vez? Mostre todas." | `at all=true` |
| "Qual o histórico de `CPEDIDO` na linha 22?" | `var` |
| "Quem chamou a linha 22?" | `stack` |
| "Onde aparece `PED123`?" | `grep` |
| "Quais fontes têm `OFINJ`?" | `files q=OFINJ` |
| "Resume o trace." | `summary` |

Dicas:

- Sempre que possível informe **fonte + linha** (ex.: `OFINJD10.PRW` linha `653`).
- Não sabe o nome exato do fonte? Peça "liste os fontes que contêm `OFINJ`".
- Linhas executadas em loop têm várias ocorrências: peça "mostre todas" ou "a 2ª execução".
- A linha pode não ter sido executada; a resposta sugere linhas próximas que têm registro.

## Entendendo a resposta

```
hits=3 (hit=1)
#1/3 09:42:54:722 OFINJD10.PRW:653 fn=OFJD10I call=OFINJD44.PRW:860
touched:
OOKTACFG(U)=NIL
stack:
OFJD10I @ OFINJD44.PRW:860
OFINJD4414_IMPORTAPEDIDO @ LIBFUNC.PRW:21
```

- `hits=3 (hit=1)`: a linha foi executada 3 vezes; você está vendo a 1ª.
- `#1/3 … fn=… call=…`: posição no tempo, fonte:linha, função atual e o ponto que a chamou.
- `touched`: variáveis **avaliadas/atribuídas naquela linha**.
- `state`: todas as variáveis do frame (com o último valor conhecido); NIL fica de fora por padrão.
- `stack`: pilha da mais interna para a mais externa (`função @ arquivo:linha`).
- `(C)`, `(N)`, `(L)`, `(D)`, `(A)`, `(O)`, `(B)` são os tipos AdvPL.
- Valores longos são truncados com `...[tamanho]` (use `max_chars=0` para ver tudo).

## Receitas

**Ver o estado completo e as variáveis ainda não avaliadas:**

```sh
python3 server.py --cli at trace.zip OFINJD10.PRW 653 --mode state --include-nil
```

**Todas as execuções de uma linha** (até `limit`, default 20):

```sh
python3 server.py --cli at trace.zip OFINJD10.PRW 653 --all --limit 5
```

**Histórico de uma variável:**

```sh
python3 server.py --cli var trace.zip OFINJD10.PRW 653 CCONTA
```

**Procurar um valor:**

```sh
python3 server.py --cli grep trace.zip --text JB06675095 --limit 10
```

**Listar fontes:**

```sh
python3 server.py --cli files trace.zip --q OFINJ
```

## Referência da tool

Uma única tool: `trplay`.

| `action` | Parâmetros | Retorno |
|---|---|---|
| `summary` | `path` | eventos, fontes, funções, período, top fontes |
| `files` | `path`, `q?`, `offset?`, `limit?` | fontes + contagem de linhas |
| `at` | `path`, `file`, `line`, `hit?`, `all?`, `mode?`, `include_nil?`, `max_chars?`, `depth?` | variáveis na linha + pilha |
| `var` | `path`, `file`, `line`, `name` | histórico do valor |
| `stack` | `path`, `file`, `line`, `hit?` | pilha de chamadas |
| `grep` | `path`, `text`, `limit?` | valores que contêm o texto |

- `path`: `.trplay` ou `.zip`; nome curto é resolvido em `TRPLAY_DIR`.
- `mode`: `touched` (padrão), `state` (escopo completo) ou `both`.
- `max_chars` (default 120) trunca valores; `limit`/`offset` paginam.
- `depth` limita quantos frames da pilha aparecem (default 8).

## Solução de problemas

| Mensagem / sintoma | O que fazer |
|---|---|
| `ERRO: arquivo nao encontrado: X (TRPLAY_DIR=...)` | Confira o caminho ou defina `TRPLAY_DIR`. |
| `ERRO: fonte nao encontrada: X (parecido: ...)` | Use `files q=...` para ver o nome gravado no trace. |
| `ERRO: sem execucao em X:Y (perto: ...)` | A linha não foi executada; tente uma das linhas sugeridas. |
| `ERRO: hit N invalido (hits=M)` | Use `hit` entre 1 e M, ou `all=true`. |
| `ERRO: informe text` | `grep` precisa de `text` (`--text` no CLI). |
| Valor cortado com `...[1234]` | Aumente `max_chars` ou use `max_chars=0`. |
| Primeira consulta demora alguns segundos | É o parse do trace; as seguintes ficam em ~10 ms. |
| Tool não aparece no OpenCode | `opencode mcp list` e recarregue a sessão (`/reload`). |
| Cache antigo/corrompido | `rm -rf ~/.cache/trplay`. |

## Cache, memória e privacidade

- Cache gzip em `~/.cache/trplay/` (chave = caminho + mtime + tamanho). Pode apagar quando quiser.
- Trace de 22 MB: ~1,6 s na primeira consulta, ~200 MB de RAM, 5 MB de cache.
- Trace de 90 MB / 703 mil eventos: ~5,6 s, ~460 MB de RAM, 15 MB de cache.
- Roda **offline**: só lê o trace local e grava o cache; não acessa rede.
- Não devolve o conteúdo do fonte — combine com o leitor de arquivos do seu agente.

## Limitações

- A variável aparece quando foi **avaliada/atribuída**; as demais ficam como não avaliadas (NIL).
- Private/static usam heurística para atribuir a variável ao frame correto (há teste de regressão).
- Formato não documentado oficialmente pela TOTVS; foi feito por engenharia reversa de traces reais. Detalhes em [docs/FORMAT.md](docs/FORMAT.md).

## Desenvolvimento

```sh
python3 -m unittest discover -s tests -v
```

Os testes geram um `.trplay` sintético (não usam dado real).

## Licença

MIT — veja [LICENSE](LICENSE).
