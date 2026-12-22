<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-lockup-dark.svg">
  <img src="docs/assets/logo-lockup-light.svg" width="377" alt="Transcriber">
</picture>

Crie legendas a partir de um arquivo ou link do YouTube com o Whisper local, revise o texto enquanto assiste ao vídeo e exporte em SRT ou VTT.

[![Tests](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml/badge.svg)](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Stars](https://img.shields.io/github/stars/BrendownFerreira/transcriber)](https://github.com/BrendownFerreira/transcriber/stargazers)

[English](README.md)

![Uma palavra transcrita errado é corrigida, as legendas são reorganizadas até todas ficarem verdes e o SRT é exportado](docs/assets/demo.gif)

## Início rápido

**Windows, sem instalar nada:** baixe o [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) e abra.
Ele ainda não tem assinatura digital, então o Windows pode exibir um aviso: escolha **Mais informações** e depois **Executar assim mesmo**. Deixe a janela aberta enquanto trabalha; feche-a para encerrar.

**Qualquer sistema,** com o Python 3.10 ou superior, o Git e o [uv](https://docs.astral.sh/uv/) instalados:

```sh
uvx --from git+https://github.com/BrendownFerreira/transcriber transcriber
```

Nos dois casos, o navegador abre em `http://127.0.0.1:8000`. A interface está em inglês: escolha uma gravação curta e clique em **Transcribe**.
No primeiro uso, o aplicativo baixa o modelo escolhido (141 MB para o `base`).
Quando a transcrição terminar, ouça a gravação, corrija uma legenda e exporte em **Export > SRT**.

## O que dá para fazer

- Coloque áudios, vídeos ou links compatíveis na fila. Escolha o idioma e o modelo ou traduza a fala para o inglês.
- Divida uma legenda na posição do cursor, junte-a à próxima ou marque o fim no ponto atual da reprodução.
- Confira sobreposições e velocidade de leitura. Ajuste as quebras para o YouTube (2 linhas de 42 caracteres) ou Shorts/Reels (1 linha de 18).
- Corrija um nome em todo o texto. As alterações são salvas automaticamente e você pode restaurar o original.
- Exporte em SRT ou VTT para o vídeo, TXT para um documento ou JSON para processar os dados.

![Opções de arquivo ou link, idioma e modelo, com a fila em andamento](docs/assets/screenshots/new.png)

![Editor escuro com a legenda atual sobre o vídeo, marcas em ciano nas linhas longas demais e uma faixa de legendas coloridas embaixo](docs/assets/screenshots/editor-dark.png)

![Biblioteca com busca, filtro de status e opções de exportação das transcrições salvas](docs/assets/screenshots/library.png)

<img src="docs/assets/screenshots/mobile.png" width="280" alt="Editor no celular, com o vídeo, a faixa de legendas e a lista">

## Opções de instalação

Para instalar pelo código-fonte ou com Docker, clone [o repositório](https://github.com/BrendownFerreira/transcriber) e entre na pasta do projeto.
O mecanismo padrão dispensa a instalação do FFmpeg e do PyTorch.

| Método | Comando | Como iniciar |
| --- | --- | --- |
| Programa para Windows | [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) | Abra o arquivo |
| pipx | `pipx install git+https://github.com/BrendownFerreira/transcriber` | `transcriber` |
| pipx + NVIDIA | `pipx install "transcriber[gpu] @ git+https://github.com/BrendownFerreira/transcriber"` | `transcriber` |
| Código-fonte (ambiente virtual) | `pip install -e ".[dev]"` | `transcriber` |
| Docker | `docker compose up -d` | [localhost:8000](http://localhost:8000) |
| Docker + NVIDIA | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build` | [localhost:8000](http://localhost:8000) |

O programa para Windows é gerado de novo a cada mudança na `main`, usa a CPU e já traz o Deno para links do YouTube.
Reserve cerca de 2 GB para as bibliotecas da NVIDIA. O Docker com placa de vídeo também precisa do NVIDIA Container Toolkit. O Compose cria a imagem localmente e mantém dados e modelos em volumes separados.
Ainda não há pacote no PyPI nem imagem de contêiner publicada.

**Vai atualizar?** O pacote `app`, o `install.py` e as rotas antigas foram removidos. Confira o [histórico de alterações](CHANGELOG.md).

### Arquivos, atualização e remoção

| | |
| --- | --- |
| Mídias e legendas | `.transcriber` na sua pasta de usuário, ou `storage/` no repositório clonado. A página **System** mostra o local exato. |
| Modelos do Whisper | `.cache/huggingface` na sua pasta de usuário. Outras ferramentas de IA podem usar a mesma pasta. |
| Atualizar | Baixe o programa de novo, rode `pipx install --force git+https://github.com/BrendownFerreira/transcriber` ou use `git pull` e `docker compose up -d --build` |
| Remover | Apague o programa ou rode `pipx uninstall transcriber`. Depois, apague as pastas acima se não quiser mais o conteúdo delas |

## Como funciona

1. O servidor local coloca o arquivo na fila ou baixa um único vídeo com o yt-dlp quando chega a vez do link.
2. O faster-whisper processa um item por vez na CPU ou GPU. O servidor guarda a mídia junto com a transcrição e os tempos.
3. O editor acompanha a reprodução e exporta as correções salvas com os tempos de cada legenda.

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

Quando o campo `status` indicar `completed`, baixe as legendas.

```sh
curl --fail "$api/jobs/$id/export?format=srt" -o clip.srt
```

Consulte o [contrato da API](docs/features/subtitle-studio.md) para importar links, trabalhar com revisões e acompanhar eventos via WebSocket.

## Configuração

Se quiser alterar os padrões, copie [`.env.example`](.env.example) para `.env` na pasta em que inicia o aplicativo. O Docker não lê esse arquivo: defina as variáveis em `environment:` no `docker-compose.yml`.

| Variável | Padrão | Opções ou função |
| --- | --- | --- |
| `STORAGE_DIR` | `storage` no repositório clonado ou `~/.transcriber` nas demais instalações | Mídia e transcrições |
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`, `large-v3-turbo` |
| `TRANSCRIPTION_DEVICE` | `auto` | `auto`, `cuda`, `cpu` |
| `ENGINE` | `faster-whisper` | Para usar o openai-whisper, instale o extra `openai` e defina `ENGINE=openai` |
| `MAX_UPLOAD_MB` | `4096` | Limite de envio em MB |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Nomes de host separados por vírgulas |

## Perguntas frequentes

### Como criar legendas para um vídeo do YouTube?

Cole o link, inicie a transcrição e revise as legendas antes de exportar em SRT. Mesmo que o endereço inclua uma playlist, só o vídeo escolhido será importado.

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

- O aplicativo não identifica quem fala nem grava as legendas na imagem. Exporte as legendas em um arquivo separado.
- Não há login. Mantenha o servidor em `127.0.0.1`. Para expô-lo à rede, use um proxy reverso com autenticação e inclua o endereço público dele em `ALLOWED_HOSTS`.
- É sua responsabilidade garantir que tem direito de usar a mídia importada por link.

## Como contribuir

Veja em [CONTRIBUTING.md](CONTRIBUTING.md) como preparar o ambiente e executar as verificações. Inclua um teste de regressão ao corrigir um erro.

## Licença

[MIT](LICENSE)
