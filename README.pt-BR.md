<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-lockup-dark.svg">
  <img src="docs/assets/logo-lockup-light.svg" width="377" alt="Transcriber">
</picture>

Transforme áudios, vídeos e links do YouTube em texto com o Whisper, no seu próprio computador. Leia, copie, corrija enquanto ouve e exporte legendas quando precisar.

[![Tests](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml/badge.svg)](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 to 3.14](https://img.shields.io/badge/python-3.12%20to%203.14-blue.svg)
[![Stars](https://img.shields.io/github/stars/BrendownFerreira/transcriber)](https://github.com/BrendownFerreira/transcriber/stargazers)

[English](README.md)

![Uma gravação é adicionada, o progresso chega ao fim, o texto abre e é copiado, e o menu de exportação oferece TXT, SRT, VTT e JSON](docs/assets/demo.gif)

## Início rápido

**Windows, sem instalar nada:** baixe o [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) e abra.
Ele ainda não tem assinatura digital, então o Windows pode exibir um aviso: escolha **Mais informações** e depois **Executar assim mesmo**. Deixe a janela aberta enquanto trabalha; feche-a para encerrar.

**Qualquer sistema,** com o Python 3.12 a 3.14, o Git e o [uv](https://docs.astral.sh/uv/) instalados:

```sh
uvx --from git+https://github.com/BrendownFerreira/transcriber transcriber
```

Nos dois casos, o navegador abre em `http://127.0.0.1:8000`. A interface está em inglês: escolha uma gravação curta e clique em **Transcribe**.
No primeiro uso, o aplicativo baixa o modelo escolhido (141 MB para o `base`).
Quando a transcrição terminar, o texto abre, pronto para copiar ou salvar em TXT.

## O que dá para fazer

- **Transcrever arquivos:** entrevistas, aulas, reuniões, podcasts e vídeos. Adicione vários e eles são processados um após o outro.
- **Transcrever links:** cole um vídeo do YouTube ou de outro site compatível com o yt-dlp.
- **Escolher como:** defina o idioma e o modelo.
- **Traduzir:** receba o texto e as legendas em outro idioma, sem perder o original. De inglês para português do Brasil, usa um modelo pequeno (227 MB); os outros pares usam um maior (2,8 GB). Cada um é baixado no primeiro uso.
- **Usar o texto:** leia em parágrafos, copie ou exporte em TXT para um documento e em JSON para scripts.
- **Corrigir enquanto ouve:** cada linha toca a partir do seu ponto na gravação. Corrija um nome no texto inteiro e restaure o original se precisar.
- **Fazer legendas:** exporte em SRT ou VTT. Divida, junte e ajuste os tempos das linhas, e refaça as quebras para o YouTube ou Shorts/Reels.
- **Guardar tudo:** a biblioteca mantém a mídia e o texto no seu computador, com busca.

![Transcrição pronta em texto corrido, com botões para copiar, exportar, editar e traduzir](docs/assets/screenshots/transcript.png)

![Opções de arquivo ou link, idioma e modelo, com a fila em andamento](docs/assets/screenshots/new.png)

O editor, para correções e legendas:

![Editor escuro com a legenda atual sobre o vídeo, marcas em ciano nas linhas longas demais e uma faixa de legendas coloridas embaixo](docs/assets/screenshots/editor-dark.png)

![Biblioteca com busca, filtro de status e opções de exportação das transcrições salvas](docs/assets/screenshots/library.png)

<img src="docs/assets/screenshots/mobile.png" width="280" alt="Transcrição no celular, com o texto abaixo dos botões de copiar, exportar, editar e traduzir">

## Opções de instalação

Para instalar pelo código-fonte ou com Docker, clone [o repositório](https://github.com/BrendownFerreira/transcriber) e entre na pasta do projeto.
O Transcriber é testado no Linux e no Windows. Pode funcionar no macOS, mas ninguém testa lá.
O mecanismo padrão dispensa a instalação do FFmpeg e do PyTorch.

| Método | Comando | Como iniciar |
| --- | --- | --- |
| Programa para Windows | [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) | Abra o arquivo |
| pipx | `pipx install git+https://github.com/BrendownFerreira/transcriber` | `transcriber` |
| pipx + NVIDIA | `pipx install "transcriber[gpu] @ git+https://github.com/BrendownFerreira/transcriber"` | `transcriber` |
| Código-fonte (ambiente virtual) | `pip install -e ".[dev]"` | `transcriber` |
| Docker, imagem pronta | `docker run -d --name transcriber -p 127.0.0.1:8000:8000 -v transcriber-data:/data -v transcriber-models:/models ghcr.io/brendownferreira/transcriber:latest` | [localhost:8000](http://localhost:8000) |
| Docker, pelo código | `docker compose up -d` | [localhost:8000](http://localhost:8000) |
| Docker + NVIDIA | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build` | [localhost:8000](http://localhost:8000) |

O programa para Windows é gerado de novo a cada mudança na `main`, usa a CPU e já traz o Deno para links do YouTube.
Reserve cerca de 2 GB para as bibliotecas da NVIDIA. O Docker com placa de vídeo também precisa do NVIDIA Container Toolkit. O Compose cria a imagem localmente e mantém dados e modelos em volumes separados.
Ainda não há pacote no PyPI.

**Vai atualizar?** O pacote `app`, o `install.py` e as rotas antigas foram removidos. Confira o [histórico de alterações](CHANGELOG.md).

### Arquivos, atualização e remoção

| | |
| --- | --- |
| Mídias e transcrições | `.transcriber` na sua pasta de usuário, ou `storage/` no repositório clonado. A página **System** mostra o local exato. |
| Modelos do Whisper e de tradução | `.cache/huggingface` na sua pasta de usuário. Outras ferramentas de IA podem usar a mesma pasta. |
| Atualizar | Baixe o programa de novo, rode `pipx install --force git+https://github.com/BrendownFerreira/transcriber` ou use `git pull` e `docker compose up -d --build` |
| Remover | Apague o programa ou rode `pipx uninstall transcriber`. Depois, apague as pastas acima se não quiser mais o conteúdo delas |

## Como funciona

1. O servidor local coloca o arquivo na fila ou baixa um único vídeo com o yt-dlp quando chega a vez do link.
2. O faster-whisper processa um item por vez na CPU ou GPU. O servidor guarda a mídia junto com a transcrição e os tempos.
3. O texto abre em parágrafos. O editor guarda o tempo de cada linha, então a mesma transcrição também vira legenda.

## API

Envie uma gravação em inglês chamada `clip.mp4` que esteja na pasta atual.

```sh
api=http://localhost:8000/api/v1
curl -F 'file=@clip.mp4' -F 'language=en' -F 'model=base' -F 'task=transcribe' "$api/jobs"
```

O servidor responde com HTTP 202 e os dados da tarefa. Cole o `id` de 32 caracteres entre as aspas e repita o GET para acompanhar o progresso.

```sh
id='0123456789abcdef0123456789abcdef'
curl "$api/jobs/$id"
```

Quando o campo `status` indicar `completed`, baixe o texto. Use `srt`, `vtt` ou `json` para os outros formatos.

```sh
curl --fail "$api/jobs/$id/export?format=txt" -o clip.txt
```

Para legendas em outro idioma, acrescente `-F 'target_language=pt'` ao envio e `&language=pt` ao download.

Para usar a partir de outro sistema, com aviso quando o texto ficar pronto, veja [Transcriber as a service](docs/features/service.md) (em inglês). O [contrato da API](docs/features/transcription.md) mostra como importar links, trabalhar com revisões e acompanhar eventos via WebSocket.

## Configuração

Se quiser alterar os padrões, copie [`.env.example`](.env.example) para `.env` na pasta em que inicia o aplicativo. O Docker não lê esse arquivo: defina as variáveis em `environment:` no `docker-compose.yml`.

| Variável | Padrão | Opções ou função |
| --- | --- | --- |
| `STORAGE_DIR` | `storage` no repositório clonado ou `~/.transcriber` nas demais instalações | Mídia e transcrições |
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`, `large-v3-turbo` |
| `TRANSCRIPTION_DEVICE` | `auto` | `auto`, `cuda`, `cpu` |
| `ENGINE` | `faster-whisper` | Para usar o openai-whisper, instale o extra `openai` e defina `ENGINE=openai` |
| `MAX_UPLOAD_MB` | `4096` | Limite de envio em MB |
| `KEEP_MEDIA_DAYS` | `forever` | Dias para guardar áudio e vídeo; `0` remove quando o texto fica pronto |
| `KEEP_JOB_DAYS` | `forever` | Dias para guardar o trabalho inteiro, com o texto |
| `MODEL_IDLE_MINUTES` | `10` | Minutos sem trabalho até o modelo sair da memória; `0` mantém carregado |
| `API_KEY` | nenhum | Chave exigida por toda a API e pelas telas |
| `WEBHOOK_HOSTS`, `WEBHOOK_SECRET` | nenhum | Sistemas avisados quando um trabalho termina e o segredo que assina o aviso |
| `MAX_QUEUE` | `0` | Trabalhos que podem esperar; `0` é sem limite |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Nomes de host separados por vírgulas |

## Perguntas frequentes

### Como transcrever um vídeo do YouTube em texto?

Cole o link e clique em **Transcribe**. O texto abre quando terminar. Mesmo que o endereço inclua uma playlist, só o vídeo escolhido será importado.

### Dá para gerar legendas também?

Sim. Toda transcrição nova guarda os tempos: escolha **Export** e depois SRT ou VTT. Para ajustar as linhas antes, abra **Edit and subtitles**.

### Por que o link do vídeo não funciona?

O yt-dlp precisa do Deno ou do Node para o YouTube e alguns outros sites. O programa para Windows e o Docker já incluem o Deno. Se o link apontar direto para um arquivo ou o site não tiver um extrator específico, envie o arquivo.

### Dá para transcrever áudio sem internet?

Sim, depois de baixar o modelo escolhido. Os arquivos locais ficam na sua máquina. A interface não tem telemetria nem carrega fontes ou CDNs externos. Para importar links, é preciso ter internet.

### Posso usar o Whisper sem placa de vídeo dedicada?

Sim. Sem uma placa NVIDIA utilizável, o aplicativo usa a CPU automaticamente. Se você definir `cuda` e o CUDA estiver indisponível, o aplicativo exibirá um erro.

### Como corrigir legendas atrasadas?

Se o atraso for constante, adiante todas as legendas. Para corrigir uma só, pause na primeira palavra e use a posição atual como início.

### Por que não consigo exportar uma transcrição antiga em SRT?

Os arquivos TXT antigos continuam na biblioteca sem marcações de tempo. Transcreva a mídia novamente para obter legendas em SRT ou VTT.

## Limites

- O aplicativo não identifica quem fala. As legendas saem em um arquivo separado, não gravadas na imagem.
- Não há usuários nem papéis. Mantenha o servidor em `127.0.0.1`. Para abrir em uma rede privada, defina `API_KEY` e inclua o nome do host em `ALLOWED_HOSTS`; na internet, use também um proxy reverso com HTTPS.
- É sua responsabilidade garantir que tem direito de usar a mídia importada por link.

## Como contribuir

Veja em [CONTRIBUTING.md](CONTRIBUTING.md) como preparar o ambiente e executar as verificações. Inclua um teste de regressão ao corrigir um erro.

## Licença

[MIT](LICENSE). Os modelos são baixados dos autores e têm licenças próprias. A tradução usa o [OPUS-MT](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-pt), da Universidade de Helsinque (CC BY 4.0), e o [MADLAD-400](https://huggingface.co/google/madlad400-3b-mt), do Google (Apache 2.0), convertidos para o CTranslate2.
