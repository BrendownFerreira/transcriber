# Plano: o Transcriber como ferramenta e como serviço local

**Estado:** aprovado em 2026-12-22. Fases 1 a 3 prontas (a 2 está em [Cleanup](../features/transcription.md#cleanup), a 3 em [service.md](../features/service.md)). Próxima: fase 4.

Documento de trabalho, em português. Quando uma fase termina, o que vale dela passa para as páginas em inglês que cuidam do assunto. No fim da última fase, este arquivo é apagado.

## Objetivo

O mesmo programa atende a dois usos, sem virar dois produtos:

- **Ferramenta:** a pessoa abre a tela, manda um arquivo ou link e lê o texto. Nada some sem ela ter pedido.
- **Serviço:** outro sistema envia mídia pela API, é avisado quando termina, busca o resultado, e o disco não enche.

A tela é um cliente da API. Tudo o que ela faz, outro sistema também faz.

**Fora do plano:** contas e papéis, várias instâncias dividindo a mesma fila, prioridade na fila, serviços pagos na nuvem, separação de quem fala e legenda gravada na imagem do vídeo.

## O que já temos e o que falta

| Já temos | Falta |
|---|---|
| Criar por arquivo ou link, fila, progresso, cancelar, repetir, apagar | Aviso ao terminar e proteção contra envio repetido |
| TXT, SRT, VTT e JSON com tempos | Legenda já ajustada numa chamada só |
| Tradução para inglês, pelo Whisper | Outros idiomas de saída, como português |
| Limpeza de envio interrompido, download que falhou e trabalho apagado | Prazo para o que terminou, limpeza manual, modelo parado na memória |
| Configuração por variável de ambiente, lida na partida | Preferências que a tela e a API mudam com o app aberto |
| Acesso só pela própria máquina, por padrão | Chave opcional para abrir na rede |

## 1. Configurações

Novas rotas: `GET /settings` e `PATCH /settings`. O valor salvo fica em `STORAGE_DIR/settings.json`.

Ordem: **variável de ambiente, depois valor salvo, depois padrão.** O que vier do ambiente aparece como travado, e a tela mostra "definido pelo servidor". Quem sobe em Docker fixa as regras sem que alguém as mude pela tela.

| Pela tela e pela API | Só pelo ambiente |
|---|---|
| Modelo padrão, regras de limpeza, tempo até liberar o modelo da memória | Pasta de dados, limite de envio, tamanho da fila, hosts permitidos, chave, destinos e segredo dos avisos |

A segunda coluna é o que afrouxaria a segurança ou tiraria o serviço do lugar. Por isso a API não muda.

## 2. Limpeza

### Regras

Mídia e trabalho têm prazos separados: a mídia pesa, o texto é pequeno e é o resultado.

| Regra | Valores | Padrão |
|---|---|---|
| Mídia | permanente, ao concluir, ou depois de N dias | **permanente** |
| Trabalho inteiro (texto e mídia) | permanente, ou depois de N dias | **permanente** |

- O envio pode trazer a própria regra, que vence a geral. Assim um sistema limpa o que é dele sem mexer no resto.
- **Manter** é uma marca por trabalho: nenhuma regra o apaga.
- Texto editado à mão nunca é apagado por regra. A mídia dele segue a regra da mídia.
- Trabalho na fila ou rodando nunca é tocado, nem os `.txt` de versões antigas.
- O prazo conta do fim do trabalho. **Ligar ou mudar uma regra não apaga nada na hora:** o que já existia ganha o prazo inteiro a partir da mudança.
- "Ao concluir" vale para o que terminar depois de ligada. Se o trabalho falhar ou for cancelado, a mídia fica mais 24 horas, para dar tempo de tentar de novo.
- Trabalho com aviso ainda por entregar não é apagado.

### Limpar agora

`POST /cleanup` com `dry_run: true` responde quantos itens sairiam e quantos MB seriam liberados. A tela mostra esse número antes de confirmar. É o caminho para resolver o que já acumulou.

### Quando roda

Na partida, ao fim de cada trabalho e a cada 10 minutos. Usa a mesma trava da fila, então não concorre com edição nem com "tentar de novo". Arquivo em uso no Windows fica para a próxima passada. Restos de gravação (`*.tmp`) saem na partida.

### Memória e modelos baixados

- O modelo sai da memória depois de 10 minutos sem trabalho; 0 mantém sempre carregado.
- A tela ganha "remover" em cada modelo baixado, sempre manual e com confirmação: a pasta de modelos é compartilhada, e outro programa pode usar o mesmo arquivo.

## 3. API para outros sistemas

Tudo é acréscimo ao `/api/v1`: quem já usa continua funcionando. Há duas recusas novas: disco sem espaço, que hoje só falha no meio do envio, e Turbo com `task=translate`, que hoje é aceito embora o modelo não tenha sido treinado para traduzir.

| Item | Como funciona |
|---|---|
| Aviso ao terminar | `callback_url` no envio. Ao concluir, falhar ou cancelar, o app manda `POST` com o estado do trabalho, e o sistema busca o texto |
| Envio repetido | Cabeçalho `Idempotency-Key`. A mesma chave devolve o trabalho que já existe; se o primeiro envio ainda está chegando, 409. A chave vale enquanto o trabalho existir |
| Legenda pronta | `GET /jobs/{id}/export?format=srt&preset=youtube` ou `shorts`. Nada é salvo |
| Fila cheia | `MAX_QUEUE`, desligado por padrão. Passou do limite, 429 com `Retry-After` |
| Disco cheio | Recusa o envio antes de gravar, com 507 |
| Queda no meio | O trabalho interrompido volta para a fila uma vez. Na segunda queda, vira falha, para não repetir sem fim |
| Acompanhamento | `/system` passa a informar o tamanho da fila |

**Regras do aviso:** só para hosts listados em `WEBHOOK_HOSTS`; vazio, o recurso fica desligado. A lista é necessária porque o destino comum é a rede interna, que a proteção de links bloqueia. Sem seguir redirecionamento. Assinado com `WEBHOOK_SECRET`, com data e id da entrega. Cinco tentativas com espera crescente, guardadas em disco para sobreviver a um reinício. O mesmo aviso pode chegar duas vezes, e o id serve para descartar a repetição.

**Chave opcional:** com `API_KEY` definida, toda a API exige `Authorization: Bearer`. A tela pede a chave uma vez e guarda num cookie que scripts não leem. Sem `API_KEY`, tudo continua como hoje. `/health` fica sempre aberto. `ALLOWED_HOSTS` permanece como está: protege contra sites maliciosos no navegador, mas não substitui a chave.

## 4. Tradução

```mermaid
flowchart LR
    media[Mídia] --> speech[Modelo de transcrição] --> original[Texto original com tempos]
    original --> exports[TXT, SRT, VTT, JSON]
    original -->|se pedir outro idioma| text[Modelo de tradução] --> translated[Texto traduzido, mesmos tempos] --> exports
```

- `target_language` no envio, opcional. Sem ele, nada muda e o segundo modelo nem é baixado.
- `POST /jobs/{id}/translations` traduz um trabalho já pronto, sem ouvir o áudio de novo.
- `transcript` e `export` aceitam `language`. Cada versão tem edição própria.
- Um modelo carregado por vez: sai o de transcrição, entra o de tradução.
- Estado novo, `translating`. Se a tradução falhar ou for cancelada, o trabalho conclui com o texto original, e a falha aparece só na tradução, que pode ser pedida de novo.
- Se o original for editado depois, a tradução aparece como desatualizada. Refazer por cima de uma tradução editada pede confirmação.
- `task=translate` continua igual: inglês, direto pelo Whisper.

**Teste antes de construir.** Áudio real, de inglês e espanhol para português e de português para inglês, com os modelos candidatos. Medimos licença, tamanho, memória, tempo, português do Brasil ou de Portugal e se a fala traduzida cabe no tempo. Comparamos traduzir trecho a trecho com juntar a frase inteira. O dono lê o resultado lado a lado e escolhe. Se nenhum servir, a fase para aí.

## 5. Telas

| Tela | O que entra |
|---|---|
| Nova transcrição | "Depois de concluir": seguir o padrão, manter, ou apagar a mídia. Na fase 4, idioma de saída no lugar da caixa "Translate to English" |
| Sistema | Seção de armazenamento: espaço usado, permanente ou limpeza automática com os prazos, "Limpar agora" com prévia, remover modelo, aviso do que está travado pelo servidor |
| Biblioteca e trabalho | Data em que a mídia ou o trabalho sai, e botão "Manter" |
| Referência da API | Exemplos de envio, aviso e exportação, além da lista de rotas |

O texto continua sendo o centro. As opções novas ficam recolhidas ou na tela de Sistema. Tudo funciona por teclado, a 360 px e nos dois temas.

## 6. Módulos

| Hoje | Depois | Guarda |
|---|---|---|
| `services/jobs.py` | `services/storage.py` | Pastas, gravação segura, trava, leitura na partida |
| | `services/jobs.py` | Fila e operações sobre trabalhos |
| | `services/pipeline.py` | Etapas: baixar, transcrever, traduzir |
| `routers/api.py` | `routers/jobs.py`, `routers/transcripts.py`, `routers/system.py` | Rotas |
| | `routers/uploads.py`, `routers/events.py` | Recebimento de arquivo e WebSocket |
| novo | `services/preferences.py` | Configurações salvas e a ordem entre as fontes |
| novo | `services/cleanup.py` | Decide o que venceu; a decisão é uma função pura, testável com relógio falso |
| novo | `services/callbacks.py` | Entrega dos avisos |
| novo, fase 4 | `services/translation.py` | Modelo de tradução |

`engine.py`, `media.py` e `subtitles.py` ficam onde estão.

## 7. Fases

Cada fase tem ramo próprio, testes, documentação e valor sozinha. A seguinte só começa com a anterior na `main`. Envio da `main` pede o OK do dono, toda vez.

| Fase | Entrega | Pronta quando |
|---|---|---|
| 0. Base | Os dois ramos já feitos: Python 3.12 a 3.14 e mapa das docs | Testes verdes em Linux, Windows e Docker |
| 1. Módulos | Divisão da seção 6, sem mudar comportamento | Os testes atuais passam sem mudar o que verificam, e o `openapi.json` sai igual |
| 2. Limpeza | Configurações, regras, limpar agora, memória e telas | Com o padrão, nada é apagado; cada regra tem teste com relógio falso; ligar uma regra não apaga nada na hora |
| 3. Serviço | Aviso, envio repetido, chave, fila, disco, legenda pronta e guia de uso como serviço | Um script de exemplo envia, recebe o aviso e baixa a legenda, com e sem chave, também entre dois contêineres |
| 4. Tradução | Teste de qualidade, depois a construção | O dono aprovou a qualidade, e um vídeo em inglês vira SRT em português |

Versões sugeridas: 1.0 com a fase 0, e depois 1.1, 1.2 e 1.3 com as fases 2, 3 e 4.

**Registros de decisão a escrever:** limpeza e ordem das configurações (fase 2), chave e avisos (fase 3), modelo de tradução (fase 4). A regra "There is no login or roles" do `AGENTS.md` muda na fase 3.

## 8. Riscos

| Risco | Como tratamos |
|---|---|
| Apagar algo que a pessoa queria | Permanente por padrão, prazo inteiro após mudar a regra, texto editado protegido, "Manter" e prévia |
| Relógio da máquina adiantado faz prazos vencerem | Não há proteção completa; a data de saída fica visível e o padrão não apaga |
| Voltar para uma versão anterior | Campos novos são acréscimos ao `job.json`, e a versão antiga os ignora. O teste da fase 2 abre os dados novos com o código anterior. Na fase 4, um trabalho parado em `translating` precisa do mesmo cuidado |
| Aviso usado para alcançar a rede interna | Lista fechada de destinos, só pelo ambiente |
| Um áudio longo segura a fila | Continua assim; `/system` mostra a fila, e o limite evita acúmulo |
| Tradução ruim | Teste de qualidade antes de construir |

## Decisões aprovadas

1. Regra nova não apaga o acumulado na hora; para isso existe "Limpar agora".
2. Texto editado nunca sai por regra.
3. Mídia de trabalho que falhou fica 24 horas mesmo com "ao concluir".
4. Modelo sai da memória após 10 minutos parado. O próximo trabalho espera carregar de novo.
5. Chave, destinos de aviso e hosts só pelo ambiente, nunca pela tela.
6. Falha na tradução não derruba a transcrição.
7. Trabalho interrompido por uma queda recomeça sozinho uma vez. Hoje vira falha e espera "tentar de novo".

Os itens 4 e 7 mudam o comportamento de quem já usa, mesmo sem configurar nada.
