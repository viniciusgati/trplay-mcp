# trplay-mcp

Servidor **MCP (stdio)** para consultar traces `.trplay` do **TOTVS Protheus** (TDS Replay) com respostas compactas — pensado para agentes de IA gastarem poucos tokens.

*An MCP stdio server to query TOTVS Protheus TDS Replay (`.trplay`) traces with token-efficient answers.*

Sem dependências: Python 3.10+ e biblioteca padrão.

## Por que

Um trace `.trplay` de 22 MB vira ~5,5 milhões de tokens se for lido inteiro. Com este servidor, cada pergunta volta em ~1–2 KB:

| Operação | Resposta | ~tokens |
|---|---|---|
| `summary` | ~300 chars | ~75 |
| `at` (padrão, `touched`) | ~320 chars | ~80 |
| `at mode=state` | ~650 chars | ~160 |
| `var` | ~180 chars | ~45 |
| `files` | ~50 chars | ~12 |
| `grep` | ~270 chars | ~70 |

O trace é lido/parseado **uma vez**, fica em memória no processo e em cache gzip em disco. Consulta quente responde em ~10 ms.

## Formato `.trplay` (engenharia reversa)

O arquivo é uma sequência de blocos:

```
[4 caracteres ASCII = tamanho do bloco em hexadecimal][bloco gzip]
[4 caracteres ASCII = tamanho do bloco em hexadecimal][bloco gzip]
...
```

Descomprimido, é texto (latin-1/CP1252, CRLF) com eventos de execução:

| Evento | Significado |
|---|---|
| `<HH:MM:SS:mmm>-ARQUIVO-LINHA-dd/mm/aaaa hh:mm:ss` | posição corrente (fonte:linha) |
| `<Push>FUNCAO` / `<Push0xendereco>METODO` | entra na função |
| `<Pop>FUNCAO` | sai da função |
| `<RETURN> valor` | valor de retorno |
| `<V>NOME (T) (escopo) = valor` | variável avaliada |
| `<I>NOME (T) (escopo) -> ARRAY/OBJECT (n) [...]` | conteúdo (seguem linhas de membros) |
| `<AADD>NOME (A) (escopo) = valor` | elemento adicionado a array |
| `<OutScope>NOME (T) (escopo)` | variável saindo de escopo |
| `<OMI>0x...` | iteração de membro de objeto |

Os `escopos` observados: `0`=elemento, `1`=public, `2`=private, `3`=static, `4`=local, `6`=SELF, `7`=parâmetro de codeblock.

Semântica importante: o trace registra a variável **quando ela é avaliada/atribuída**, não um snapshot de todas as linhas. A lista completa de locais/parâmetros vem dos `<OutScope>` no `<Pop>`. Este servidor reconstrói o estado do frame a partir disso.

## Instalação

```sh
git clone https://github.com/viniciusgati/trplay-mcp.git
# nada a instalar: um arquivo Python
```

### OpenCode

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

### Claude Code

```sh
claude mcp add trplay -- python3 /caminho/para/trplay-mcp/server.py
```

### Claude Desktop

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

## Uso

Uma tool: `trplay`.

| `action` | Parâmetros | Retorno |
|---|---|---|
| `summary` | `path` | eventos, fontes, funções, período, top fontes |
| `files` | `path`, `q?`, `offset?`, `limit?` | fontes + contagem de linhas |
| `at` | `path`, `file`, `line`, `hit?`, `all?`, `mode?`, `include_nil?`, `max_chars?`, `depth?` | variáveis na linha + pilha |
| `var` | `path`, `file`, `line`, `name` | histórico do valor |
| `stack` | `path`, `file`, `line`, `hit?` | pilha de chamadas |
| `grep` | `path`, `text`, `limit?` | valores que contêm o texto |

- `path`: `.trplay` ou `.zip`; nome curto é resolvido em `TRPLAY_DIR` (default `~/Downloads`).
- `mode`: `touched` (padrão, só o avaliado na linha), `state` (escopo completo) ou `both`.
- `max_chars` (default 120) trunca valores longos; `limit`/`offset` paginam.

Exemplo:

```
trplay(action="at", path="replay.zip", file="OFINJD10.PRW", line=653)
→ hits=3 (hit=1)
  #1/3 09:42:54:722 OFINJD10.PRW:653 fn=OFJD10I call=OFINJD44.PRW:860
  touched:
  OOKTACFG(U)=NIL
  stack:
  OFJD10I @ OFINJD44.PRW:860
  OFINJD4414_IMPORTAPEDIDO @ LIBFUNC.PRW:21
  ...
```

Também funciona como CLI:

```sh
python3 server.py --cli summary trace.zip
python3 server.py --cli at trace.zip OFINJD10.PRW 653
```

## Cache e memória

- Cache gzip em `~/.cache/trplay/` (chave = caminho + mtime + tamanho). Apague a pasta para limpar.
- Trace de 22 MB: ~1,6 s na primeira consulta, ~200 MB de RAM, 5 MB de cache.
- Trace de 90 MB / 703 mil eventos: ~5,6 s, ~460 MB de RAM, 15 MB de cache.
- `TRPLAY_DIR` muda o diretório padrão de busca.

## Limitações

- Variáveis só aparecem quando avaliadas; as demais ficam como não avaliadas (NIL).
- Private/static usam heurística para atribuir a variável ao frame correto (há teste de regressão).
- Não devolve o conteúdo do fonte; use o editor/leitor de arquivos para isso.
- Formato não documentado oficialmente pela TOTVS; reverse-engineered a partir de traces reais.

## Testes

```sh
python3 -m unittest discover -s tests -v
```

Os testes geram um `.trplay` sintético (não usam trace real).

## Licença

MIT — veja [LICENSE](LICENSE).
