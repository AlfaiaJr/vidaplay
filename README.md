# VidaPlay

Aplicação de escalas do departamento de transmissão do Encontro Vida. Python 3.12, FastAPI, templates Jinja2 e SQLite, com interface responsiva em português.

## Iniciar com Docker

1. Copie `.env.example` para `.env` (`Copy-Item .env.example .env` no PowerShell).
2. Defina `ADMIN_NAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` (mínimo de 12 caracteres) e `SECRET_KEY` (chave aleatória de pelo menos 32 caracteres). Os valores de exemplo precisam ser substituídos.
3. Execute `docker compose up --build -d`.
4. Acesse http://localhost:8000 e entre com o administrador definido no `.env`.

Se o `.env` já existir, preserve-o e ajuste os valores necessários. O administrador é criado somente na primeira inicialização do banco; alterações posteriores no `.env` não redefinem a senha. Use Minha conta para trocar a senha.

`docker compose logs -f` acompanha os logs. `docker compose down` encerra o serviço preservando os dados. O banco fica no volume `vidaplay_data`; não use `down -v` se desejar preservá-lo. Faça backup consistente do volume com o serviço parado.

## Usar

A navegação está dividida em páginas: **Visão geral** (`/`), **Escalas** (`/escalas`), **Equipes** (`/equipes`), **Membros** (`/membros`), **Funções** (`/funcoes`), **Disponibilidade** (`/disponibilidade`), **Minha conta** (`/conta`) e **Configurações** (`/configuracoes`, somente administradores). A aba Gerar escala (`/escalas/nova`) separa o formulário da listagem de transmissões. Após salvar, os formulários retornam à área correspondente; uma escala gerada abre a listagem.

O administrador cadastra equipes, funções e usuários, escolhendo o perfil de acesso. As funções iniciais são Câmera, Roteiro, Gráficos e Corte; outras podem ser cadastradas.

- **Administrador:** gerencia usuários, perfis, equipes, funções, todas as escalas e identidade visual. Pode criar outros administradores, inclusive sem equipe ou função de transmissão.
- **Líder de equipe:** gera e altera escalas apenas da própria equipe, acompanha presenças e indisponibilidades desse grupo. Não gerencia usuários, perfis ou configurações.
- **Membro:** visualiza as escalas em que participa, responde pela própria presença e registra sua indisponibilidade.

Em **Membros → Usuários e permissões**, administradores também podem alterar o perfil e a equipe de usuários existentes. O sistema impede remover o acesso do último administrador. Membros e líderes precisam de uma equipe; somente membros precisam de ao menos uma função no cadastro. Um líder que também atua na transmissão deve receber suas funções no cadastro. As permissões são verificadas no servidor a cada ação.

O e-mail é opcional no cadastro de membros. Para testar sem e-mail, informe um **nome de usuário** (por exemplo, `joao.camera`) e uma senha inicial. O login aceita e-mail ou usuário. Nomes de usuário são únicos e usam de 3 a 40 letras sem acento, números, pontos, hífens ou sublinhados. Contas existentes continuam acessando com seu e-mail; a atualização do banco é automática e preserva os cadastros.

Ao gerar uma transmissão, escolha data, horário, equipe e funções necessárias. Cada função recebe uma pessoa habilitada; a distribuição considera o número de participações, indisponibilidades e outras escalas no mesmo dia. Se não for possível preencher tudo, a operação inteira é cancelada. Para várias posições de câmera, cadastre funções distintas como Câmera 1 e Câmera 2.

Cada membro visualiza suas escalas, confirma presença ou informa ausência com justificativa. Também pode informar indisponibilidade antecipada com data e motivo. Isso marca como ausentes participações existentes nesse dia e impede novas alocações. Remover a indisponibilidade não confirma automaticamente participações antigas. O administrador acompanha respostas e motivos; ausências exigem reorganização pela liderança e não provocam substituição automática.

Administradores e líderes podem usar **Editar escala** para alterar título, data, horário e participantes. A equipe original é mantida. Só são aceitos membros habilitados da equipe, sem conflito de agenda ou indisponibilidade. Cada pessoa ocupa uma função. Deixar uma função sem participante remove essa posição. Novos participantes ficam pendentes; mudar data ou horário exige nova confirmação de todos. Ao alterar somente o título, as respostas são preservadas.

## Identidade visual

No menu **Configurações**, administradores escolhem a cor principal, a cor do menu e a cor de fundo, além de enviar ou remover a logo. A personalização é global, incluindo o login. A logo aceita PNG, JPG e WebP de até 2 MB e 4 megapixels; a imagem é validada e convertida para PNG. Cores e logo ficam no SQLite e são preservadas no volume Docker. Não escolher um novo arquivo mantém a logo atual; a opção de remoção restaura o nome VidaPlay. Os cadastros existentes são preservados pela migração automática.

## Desenvolvimento e testes

Estrutura: `src/main.py` contém rotas, autenticação e persistência; `src/templates/` contém as páginas; `assets/` contém estilos; `tests/` contém testes de integração com pytest e TestClient.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
# Exporte as variáveis do .env no terminal antes de iniciar sem Docker.
uvicorn src.main:app --reload
python -m pytest -q
```

Verificação com Docker sem Python local:

```powershell
docker build -t vidaplay .
docker run --rm --user root --mount "type=bind,source=${PWD},target=/workspace" -w /workspace vidaplay sh -c "pip install -r requirements-dev.txt && python -m pytest -q"
```

Use quatro espaços e nomes Python em `snake_case`. Os testes verificam perfis e isolamento entre equipes, proteção do último administrador, CSRF, login com ou sem e-mail, migração do banco, geração e edição de escalas, indisponibilidade, respostas, troca de senha, upload e persistência da identidade visual. Não há limiar de cobertura definido.

`requirements.lock` fixa também as dependências transitivas de produção. Atualize-o junto com `requirements.txt` ao atualizar pacotes.

## Configuração e publicação

Senhas são armazenadas com scrypt; sessões usam cookies assinados, HttpOnly e SameSite, com proteção CSRF nos formulários. `.env` e dados locais são ignorados pelo Git. Motivos de ausência são visíveis aos membros da mesma escala, à liderança da equipe e à administração; evite registrar informações sensíveis desnecessárias.

Os horários são locais, sem conversão de fuso. Antes de publicar na internet, configure HTTPS em um proxy reverso, `COOKIE_SECURE=true` e limitação de tentativas de login no proxy. A aplicação não oferece recuperação de senha por e-mail, notificações ou edição dos dados pessoais e funções de membros existentes nesta versão. Perfil e equipe podem ser alterados; substituições nas escalas são manuais. A fonte remota é opcional; a interface funciona com fontes locais de fallback.
