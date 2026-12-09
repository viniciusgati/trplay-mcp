# Formato `.trplay` (engenharia reversa)

Documento de apoio ao [README](../README.md). Não é documentação oficial da TOTVS.

## 1. Empacotamento

O arquivo é uma sequência de blocos independentes:

```
[4 caracteres ASCII = tamanho do bloco comprimido em hexadecimal][bloco gzip]
[4 caracteres ASCII = tamanho do bloco comprimido em hexadecimal][bloco gzip]
...
```

Exemplo real (início de um trace):

```
31 45 37 36 1F 8B 08 00 ...   ->  "1E76" (0x1E76 = 7798 bytes) + gzip
31 35 32 37 1F 8B 08 00 ...   ->  "1527" (0x1527 = 5415 bytes) + gzip
```

Cada bloco descomprime para um pedaço de texto. A concatenação de todos os
blocos é o log completo. Não há índice central: para ler, é só iterar
`tamanho + blob` até o fim do arquivo.

Também é comum o trace vir dentro de um `.zip` (`replay_..._without_lib.zip`),
com um único `.trplay` dentro.

## 2. Texto

- Codificação: latin-1/CP1252 (não é UTF-8).
- Quebras de linha: CRLF (`\r\n`).
- O texto é uma sequência de eventos, um por linha.
- **Valores de string podem conter `\n` cru**, então um registro pode ocupar
  várias linhas. O parser trata como continuação qualquer linha que não comece
  com um prefixo conhecido (`<...>`, `NOME (T) (escopo)...`).
- Linha em branco encerra um bloco de conteúdo de array/objeto.

## 3. Eventos

| Evento | Exemplo | Significado |
|---|---|---|
| posição | `<09:42:54:722>-OFINJD10.PRW-653-7/12/2026 10:32:12` | hora, fonte, linha e data/hora de referência do fonte |
| push | `<Push>OFJD10I` | entrou na função `OFJD10I` |
| push de método | `<Push0x000001E94FBF7C40>ORPM:GETJDCODE` | entrou no método (endereço do objeto) |
| push de codeblock | `<Push>(CB){|| ... }` | executou um bloco de código |
| pop | `<Pop>OFJD10I` | saiu da função |
| retorno | `<RETURN> .T.` | valor retornado |
| variável | `<V>CPEDJD (C) (4) = "JB06675095  "` | variável avaliada/atribuída |
| conteúdo | `<I>APECASNAOENCONTRADAS (A) (4) -> ARRAY (0) [...]` | conteúdo de array/objeto (seguem linhas de membros) |
| array add | `<AADD>SELF:AOK (A) (6) = "Sim"` | elemento adicionado |
| saída de escopo | `<OutScope>CPEDJD (C) (4)` | variável deixando o escopo |
| membro de objeto | `<OMI>0x000001E8826BB5A0` | iteração de membro |

Linhas de membros de um `<I>`:

```
OALERT (O) (4):BCLOSE -> U (0) []
ATOKENS (A) (4)[1] -> C (4) [HTML]
XRETINFO (O) (4):REALNAME -> C (15) [partDescription]
```

## 4. Escopos

O número entre parênteses depois do tipo indica o escopo:

| ID | Escopo |
|---|---|
| 0 | elemento (array/objeto) |
| 1 | public |
| 2 | private |
| 3 | static |
| 4 | local (inclui parâmetros) |
| 6 | SELF (membro do objeto) |
| 7 | parâmetro de codeblock |

## 5. Semântica da execução

- O marcador de posição muda a linha corrente do frame do topo da pilha.
- Os `<V>/<I>/<AADD>` logo após uma posição são as variáveis **daquela linha**.
- Os `<V>` logo após um `<Push>` são os **parâmetros recebidos** pela função.
- `<RETURN>` e `<Pop>` fecham a função; os `<OutScope>` que vêm em seguida
  listam **todas** as variáveis que saíram de escopo (locais, parâmetros e
  private), mesmo as que nunca apareceram em um `<V>`.
- Como o log registra a variável **quando ela é avaliada**, não existe snapshot
  de todas as linhas. Para saber "quais variáveis existem na linha X", é
  preciso combinar os `<V>` até ali com a lista de `<OutScope>` do `<Pop>`.
- Codeblocks são frames próprios e não têm marcador de posição; a linha
  corrente continua sendo a do ponto onde foram chamados.
- `private` pertence ao programa que a criou (e é visível aos chamados), então
  pode ser avaliada dentro de um codeblock/função interna. `static` pertence ao
  arquivo-fonte. O servidor usa essas regras para recolocar o valor no frame
  certo.
- A data/hora após a linha (`7/12/2026 10:32:12`) é a data de referência do
  fonte compilado, útil para saber se o fonte local é da mesma versão.

## 6. Tipos AdvPL observados

`C` (string), `N` (numérico), `L` (lógico), `D` (data), `A` (array),
`O` (objeto), `B` (codeblock), `J` (JSON), `U` (nil/indefinido).

Referências: `[E]OBJETO (O) (n)` indica instância/ponteiro; `[RF]` indica
referência a função/metodo.

## 7. Notas para quem for implementar outro parser

- Não tente ler linha a linha sem tratar continuação: strings longas quebram.
- O tamanho do bloco é hexadecimal em ASCII, não binário.
- Blocos gzip são independentes (não é um único stream gzip).
- `\r\n` é o separador; `\n` sozinho aparece dentro de valores.
- O mesmo arquivo fonte pode aparecer centenas de vezes no trace.
- O volume cresce rápido: 1,7 MB compactado → 22 MB de texto → 177 mil
  posições; traces maiores passam de 700 mil posições.
