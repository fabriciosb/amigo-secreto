# Amigo Secreto

[Abra o site](https://fabriciosb.github.io/amigo-secreto/) ou acesse a [área do administrador](https://fabriciosb.github.io/amigo-secreto/#administrador).

## Como jogar

1. Na área do administrador, informe a senha do site, o nome do grupo, um código para compartilhar e de 2 a 49 participantes. Clique em **Finalizar e sortear**.
2. Envie o endereço do site e o código do grupo aos participantes. Cada pessoa escolhe o grupo, digita o código e seleciona o próprio nome.
3. Ao abrir pela primeira vez, confirme seu nome e escolha se deseja criar um PIN de seis dígitos. Use **Ocultar e voltar** ao terminar.

A lista mostra **Ainda não aberto** em azul, **Protegido por PIN** em verde e **Aberto sem PIN** em âmbar. O primeiro acesso a um nome depende da confiança entre os participantes. Quem conhece o código pode abrir um nome disponível. Guarde seu PIN para consultas futuras.

O servidor embaralha os nomes uma vez e liga cada pessoa à seguinte, fechando um único ciclo. A página pública exibe os nomes dos grupos. A lista de participantes exige o código e aparece em ordem alfabética. Cada consulta autorizada ao sorteio retorna apenas um destinatário.

## Executar localmente

Requisitos: Python 3.13 ou superior e [uv](https://docs.astral.sh/uv/). No diretório do projeto, execute os comandos abaixo em Bash ou Zsh. Defina uma senha de administrador que usará na interface.

```sh
uv sync --locked
export APP_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
read -rs 'ADMIN_PASSWORD?Senha do administrador: '  # Zsh
export ADMIN_PASSWORD
uv run uvicorn src.local:from_environment --factory --host 127.0.0.1 --port 8000
```

No Bash, use `read -rs -p 'Senha do administrador: ' ADMIN_PASSWORD` no lugar da linha de leitura do Zsh. Abra [localhost:8000](http://localhost:8000). O banco local fica em `.local/game.sqlite3`. Para reutilizar um banco existente após encerrar o terminal, preserve a mesma `APP_KEY` em um gerenciador de segredos. Ela protege os verificadores dos códigos e PINs.

```sh
uv run python -m unittest discover -s tests -v
```

## Publicação

O frontend estático está em `public/`. O GitHub Actions publica essa pasta no Pages ao atualizar a branch `main`. A variável de repositório `API_ORIGIN` aponta para o Worker. O banco Cloudflare D1 mantém os grupos, os sorteios e o estado de acesso. O navegador recebe um token por grupo com validade de uma hora. Oito tentativas incorretas em cinco minutos bloqueiam temporariamente a credencial correspondente.

Para atualizar o backend deste repositório, use Node.js 22 ou superior com npm, uv e uma conta Cloudflare autorizada para o banco configurado em `wrangler.jsonc`.

```sh
uv sync --locked
npx wrangler login
npx wrangler d1 migrations apply DB --remote
uv run pywrangler deploy
```

A implantação original usa os segredos de Worker `ADMIN_PASSWORD` e `APP_KEY`. Para trocar a senha administrativa, execute `npx wrangler secret put ADMIN_PASSWORD`. Preserve a mesma `APP_KEY` ao atualizar ou restaurar o banco.

**Para instalar em outra conta**, crie um banco com `npx wrangler d1 create amigo-secreto` e substitua o `database_id` pela identificação retornada. Aplique a migração e publique o Worker com os dois segredos. A opção `--secrets-file` do comando de deploy aceita um arquivo JSON privado com essas duas chaves. Gere uma `APP_KEY` aleatória de pelo menos 32 bytes. Guarde segredos fora do repositório. Configure `API_ORIGIN` com a origem HTTPS retornada pelo deploy e selecione **Settings → Pages → GitHub Actions** no novo repositório público.

A hospedagem usa os domínios incluídos do GitHub Pages e do Cloudflare Workers. Consulte os [limites do Workers Free](https://developers.cloudflare.com/workers/platform/pricing/) e as [cotas gratuitas do D1](https://developers.cloudflare.com/d1/platform/pricing/).
