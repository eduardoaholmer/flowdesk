# 04 — Design da API

## 1. Convenções gerais

- **Base URL**: `/api/v1`. Versionamento vai no path (não em header) para ser visível e cacheável trivialmente — mudança incompatível de contrato nasce como `/api/v2`, o contrato anterior continua servido até deprecação formal.
- **Formato**: JSON em request e response (`Content-Type: application/json`). Datas em ISO 8601 UTC (`2026-07-13T14:30:00Z`). IDs em UUID string.
- **Envelope de resposta**: ver `CLAUDE.md` §8 (`{ data }`, `{ data, meta }` para coleções, `{ error }` para falhas).
- **Autenticação**: header `Authorization: Bearer <access_token>` em toda rota exceto `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`. Refresh token trafega apenas via cookie `HttpOnly`.
- **Autorização**: declarada por rota na tabela de cada recurso abaixo, resolvida via `Depends(require_permission(Permission.X))` (`CLAUDE.md` §10, implementado desde a Sprint 5 — `core/authorization.py`). Papéis: `OWNER > ADMIN > MEMBER > GUEST` (matriz completa por permissão em `docs/07-security.md` §8).
- **Paginação**: cursor-based para coleções de alto volume (`issues`, `activity_logs`, `notifications`) — `?cursor=<opaque>&limit=50` (default `limit=20`, máx `100`); offset-based (`?page=1&per_page=20`) para coleções pequenas e estáveis (`members`, `teams`, `labels`, `projects`) onde "ir para a página 5" é uma interação real de UI. Justificativa em ADR (ver `docs/09-decision-log.md`, nota em ADR-002): cursor evita o problema de paginação instável quando novas issues são inseridas entre páginas; offset é aceitável quando o volume é pequeno o suficiente para nunca importar.
- **Filtros**: query params nomeados por campo (`?status=in_progress&assignee_id=<uuid>&label=bug`), combináveis com AND. Múltiplos valores do mesmo campo = OR dentro do campo (`?status=todo&status=in_progress`).
- **Ordenação**: `?sort=-updated_at` (prefixo `-` = descendente). Campo default documentado por recurso.
- **Idempotência**: `POST` de criação aceita header opcional `Idempotency-Key`; requisições repetidas com a mesma chave dentro de 24h retornam a resposta original em vez de duplicar o recurso (mitigação de duplo-clique/retry de rede).
- **Concorrência otimista**: recursos versionados (`issues`) exigem `If-Match: <version>` em `PATCH`; divergência retorna `409 Conflict` (`code: "version_conflict"`).

### Códigos HTTP usados

| Código | Uso |
|---|---|
| 200 | Sucesso em leitura ou atualização |
| 201 | Criação de recurso (corpo contém o recurso criado) |
| 204 | Sucesso sem corpo (ex.: `DELETE`) |
| 400 | Requisição malformada (JSON inválido) |
| 401 | Não autenticado / token inválido ou expirado |
| 403 | Autenticado, mas sem permissão para a ação |
| 404 | Recurso não encontrado (ou existe, mas fora do workspace do usuário — nunca vazamos a distinção) |
| 409 | Conflito (duplicidade, versão otimista divergente, transição de estado inválida) |
| 422 | Corpo válido como JSON, mas falha de validação de schema |
| 429 | Rate limit excedido |
| 500 | Erro não tratado (logado, nunca detalhado ao cliente) |

## 2. Autenticação (`/auth`)

| Ação | Endpoint | Auth | Request | Response | Códigos |
|---|---|---|---|---|---|
| Registrar | `POST /auth/register` | Nenhuma | `{ name, email, password }` | `{ data: { user } }` | 201, 409 (`email_already_registered`), 422 |
| Login | `POST /auth/login` | Nenhuma | `{ email, password }` | `{ data: { access_token, user } }` + cookies `refresh_token`/`csrf_token` | 200, 401 (`invalid_credentials`), 429 |
| Refresh | `POST /auth/refresh` | Cookie `refresh_token` + header `X-CSRF-Token` | — | `{ data: { access_token } }` + rotaciona cookie `refresh_token` | 200, 401 (`invalid_refresh_token`) |
| Logout | `POST /auth/logout` | Bearer | — | 204, limpa cookies, revoga a sessão atual no banco | 204, 401 |
| Logout global | `POST /auth/logout-all` | Bearer | — | 204, limpa cookies, revoga **todas** as sessões do usuário | 204, 401 |
| Solicitar reset de senha | `POST /auth/password-reset/request` | Nenhuma | `{ email }` | 202, sempre — nunca 200/404 conforme o e-mail exista ou não (anti-enumeration, `docs/07-security.md` §10); token nunca aparece no corpo da resposta | 202, 422, 429 |
| Confirmar reset de senha | `POST /auth/password-reset/confirm` | Nenhuma | `{ token, new_password }` | 204, troca a senha e revoga todas as sessões ativas do usuário (mesmo efeito de `logout-all`) | 204, 401 (`invalid_password_reset_token`), 422, 429 |
| Login social — início | `GET /auth/{provider}/login` | Nenhuma | `provider` = `google` \| `github` (path) | 302 para o provedor + cookie `oauth_state` (`SameSite=Lax`, 10 min) | 302 (inclusive para provedor desligado — ver nota abaixo), 422 (`provider` fora do enum) |
| Login social — callback | `GET /auth/{provider}/callback` | Nenhuma | `code`, `state` (query, enviados pelo provedor) | 302 para `{FRONTEND_BASE_URL}/oauth/callback` (sucesso: também seta `refresh_token`/`csrf_token`/`remember_me`, mesmo formato de `POST /auth/login`; erro: `?error={code}` na query) | 302, 422 (`provider` fora do enum) |

Regras de negócio notáveis: `register` não realiza login automático (fluxo explícito, evita ambiguidade de estado); `refresh` fora do padrão (detecção de reuso de refresh token revogado, que revoga a sessão inteira) está detalhado em `docs/07-security.md`. `GET /users/me` (perfil do usuário autenticado) vive em `/users`, não em `/auth` — ver §2.1: é um recurso (o usuário), não uma ação de autenticação. `password-reset/request` (RF-AUTH-06, Sprint 9) não tem uma "resposta de sucesso" que revele existência de e-mail — o efeito real (token criado, e-mail "enviado") só é observável indiretamente; não existe infraestrutura de e-mail transacional real ainda (`core/mail.py::MailSender`, ADR-017), o token só chega a quem tem acesso ao mecanismo de envio configurado, nunca à resposta HTTP.

**Login social (Google/GitHub), Authorization Code flow — ADR-061.** As duas rotas acima são deliberadamente as únicas deste router que nunca respondem com o envelope JSON padrão de erro (§8 do `CLAUDE.md`), nem em falha: são alvo de navegação de página inteira do navegador (o usuário chega a `/auth/{provider}/login` clicando num link, não via `fetch`/`axios`), então tanto sucesso quanto erro sempre terminam em um `302` de volta para a SPA — um JSON cru nunca chega a aparecer numa aba do navegador. `GET /auth/{provider}/callback?error=<code>` é como o frontend (`OAuthCallbackPage`, `/oauth/callback`) descobre que algo deu errado; os `code`s possíveis são os mesmos do catálogo de erros (§11): `oauth_authentication_failed`, `oauth_provider_not_configured`, `oauth_email_already_registered`. Não há uma resposta JSON de sucesso nesta rota — diferente de `POST /auth/login`, o access token nunca aparece na URL de redirect (nunca em query string/fragment, que ficam em logs de acesso e histórico do navegador); o frontend obtém o access token chamando `POST /auth/refresh` normalmente a partir do cookie `refresh_token` que o callback já deixou pronto, o mesmo mecanismo que uma recarga de página usa (`AuthBootstrap`).

Find-or-create/link acontece inteiramente no backend (`AuthService.login_with_oauth`): identidade social já vinculada → mesma conta de sempre; nenhuma identidade mas e-mail (verificado pelo provedor) já tem conta → vincula a essa conta em vez de duplicar; nenhuma das duas → cria conta nova sem senha (`password_hash NULL`, só possível via login social — `POST /auth/login` recusa com `invalid_credentials` uma conta assim, o mesmo `code` de e-mail/senha incorretos, para não revelar que a conta existe mas não tem senha). Cada provedor é opt-in por ambiente (`GOOGLE_CLIENT_ID`/`GITHUB_CLIENT_ID` em `core/config.py`) — um provedor sem `client_id` configurado responde com o erro `oauth_provider_not_configured` em vez de tentar chamá-lo sem credenciais.

### 2.1 Usuários (`/users`)

| Ação | Endpoint | Auth | Response | Códigos |
|---|---|---|---|---|
| Perfil próprio | `GET /users/me` | Bearer | `{ data: { user } }` | 200, 401 (`invalid_token`) |

Desde a Sprint 11.1, `user` (em `GET /users/me`, `POST /auth/login` e `POST /demo/sessions`) inclui `demo_expires_at`: `null` para conta real, o instante em que a sessão deixa de valer para a conta de um sandbox da demo pública (ADR-078). Campo aditivo.

Desde a Sprint 4, `GET /users/me` inclui `workspaces: [{ id, name, slug, role }]` — um resumo de cada workspace do qual o usuário é membro e o papel que ocupa nele (ADR-008, impacto futuro; ADR-009). Não é o `workspace` completo (sem `description`/timestamps) — só o suficiente para a UI listar/alternar entre workspaces sem uma chamada extra a `GET /workspaces`.

### 2.2 Demo pública (`/demo`)

Sprint 11.2, ADR-078. Porta de entrada da demo do portfólio: cada chamada cria um sandbox próprio, já populado, e abre a sessão do visitante nele.

| Ação | Endpoint | Auth | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar sessão de demo | `POST /demo/sessions` | Nenhuma | — | `{ data: { access_token, user, workspace } }` + cookies `refresh_token`/`csrf_token`/`remember_me` (mesmo formato de `POST /auth/login` com "lembrar de mim") | 201, 429 (`rate_limited`, `demo_capacity_reached`) |

- `user` é o visitante (`name: "Visitante"`, e-mail em `@demo-<token>.flowdesk.invalid`, sem senha) e `user.demo_expires_at` diz quando a demo acaba: 24h depois da criação, sem renovação. Passado esse instante, o access token e o refresh token deixam de valer (`invalid_token`/`invalid_refresh_token`).
- `workspace` é o `WorkspaceResponse` de §3 (o visitante é `OWNER`), para o frontend abrir direto em `/w/{slug}`. O sandbox traz quatro colegas fictícios, projetos, labels, ~30 issues (algumas com sub-issues), comentários com menções e notificações, todos com datas relativas ao momento da criação.
- Dentro do sandbox valem as restrições de §3 (`demo_action_not_allowed`) e, fora dele, a conta não cria nem entra em outro workspace.
- Antes de criar, a rota apaga fisicamente até 20 sandboxes já expirados (com os usuários deles). Não há job agendado.
- `429 rate_limited`: mais de 20 chamadas por hora vindas do mesmo IP (`docs/07-security.md` §6). `429 demo_capacity_reached`: já existem `DEMO_MAX_ACTIVE_SANDBOXES` sandboxes ativos (padrão 200; `0` desliga a demo). O teto é checado por contagem antes do insert, então chamadas simultâneas podem passar dele por poucas unidades.

## 3. Workspaces (`/workspaces`)

Implementado na Sprint 4 (`docs/09-decision-log.md` ADR-009 tem o racional de cada desvio em relação ao esboço original abaixo).

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST /workspaces` | Qualquer usuário autenticado, exceto conta da demo (`require_full_account`) | `{ name, slug?, description? }` | `{ data: { workspace } }`, criador vira `OWNER`. `slug` omitido é gerado a partir de `name` | 201, 403 (`demo_action_not_allowed`), 409 (`slug_taken`), 422 |
| Listar minhas | `GET /workspaces?page=&per_page=` | Autenticado | — | `{ data: [workspace], meta }` | 200 |
| Detalhe | `GET /workspaces/{workspace_id}` | Membro do workspace | — | `{ data: { workspace } }` | 200, 404 |
| Atualizar | `PATCH /workspaces/{workspace_id}` | `workspace.update` (`OWNER`/`ADMIN`) | `{ name?, slug?, description? }` | `{ data: { workspace } }` | 200, 403, 404, 409 (`slug_taken`) |
| Excluir | `DELETE /workspaces/{workspace_id}` | `workspace.delete` (só `OWNER`) | — | 204 (soft delete) | 204, 403, 404 |

**Sandbox da demo pública (Sprint 11.1, ADR-078)**: num workspace com `demo_expires_at`, `workspace.invite`, `workspace.manage_integrations`, `workspace.delete` e `attachment.create` respondem **403 `demo_action_not_allowed`** para qualquer papel, inclusive `OWNER`, e acima de qualquer override. Vale para toda rota que exige uma dessas permissões (convites, integração com GitHub, excluir workspace, enviar anexo). O `code` próprio, diferente de `permission_denied`, deixa o frontend dizer que a ação não existe na demo, e não que falta papel.

Não-membro em `workspace_id` existente recebe **404**, nunca **403** — mesmo racional anti-enumeration do resto da API (§1: "existe, mas fora do workspace do usuário — nunca vazamos a distinção"). `403` só ocorre quando o chamador **é** membro mas não tem o papel exigido pela ação.

`Atualizar` corrigido para `OWNER`/`ADMIN` (Sprint 12.3, M2 fase 2) — a matriz de permissões (`core/authorization.py`) sempre concedeu `ADMIN` todas as permissões exceto `WORKSPACE_DELETE`; esta tabela documentava `OWNER` como único papel autorizado a atualizar desde a redação original, uma divergência nunca corrigida (código e frontend — `WorkspaceGeneralSettings.tsx`'s `canEdit` — sempre concordaram entre si, só esta tabela estava errada).

### Membros (`/workspaces/{workspace_id}/members`)

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Listar | `GET .../members?page=&per_page=&role=` | `workspace.view` (qualquer papel) | — | `{ data: [member], meta }` | 200, 404 |
| Sair | `DELETE .../members/me` | Membro (sem permissão específica) | — | 204 | 204, 404, 409 (`sole_owner_cannot_leave`) |
| Alterar papel | `PATCH .../members/{member_id}` | `member.update_role` (`OWNER`/`ADMIN`, exceto sobre outro `OWNER`) | `{ role }` (`role` ≠ `OWNER`) | `{ data: { member } }` | 200, 403 (`permission_denied`, `cannot_manage_owner`), 404 (`workspace_not_found`, `member_not_found`), 409 (`cannot_manage_own_membership`), 422 |
| Remover membro | `DELETE .../members/{member_id}` | `member.remove` (`OWNER`/`ADMIN`, exceto sobre outro `OWNER`) | — | 204 | 204, 403 (`permission_denied`, `cannot_manage_owner`), 404 (`workspace_not_found`, `member_not_found`), 409 (`cannot_manage_own_membership`) |
| Convidar | `POST .../invitations` | `workspace.invite` (`OWNER`/`ADMIN`) | `{ email, role }` (`role` ≠ `OWNER` e nunca acima do papel de quem convida) | `{ data: { invitation } }` — `token` em texto plano só nesta resposta (§3.2) | 201, 403 (`permission_denied`, `cannot_grant_role_above_own`), 404, 409 (`already_member`, `invitation_already_pending`) |
| Listar convites | `GET .../invitations?page=&per_page=` | `workspace.invite` (`OWNER`/`ADMIN`) | — | `{ data: [invitation], meta }` (sem `token`) | 200, 403, 404 |
| Cancelar convite | `DELETE .../invitations/{invitation_id}` | `workspace.invite` (`OWNER`/`ADMIN`) | — | 204 (soft delete) | 204, 403, 404 |
| Reenviar convite | `POST .../invitations/{invitation_id}/resend` | `workspace.invite` (`OWNER`/`ADMIN`) | — | `{ data: { invitation } }` — novo `token` em texto plano (§3.2) | 200, 403, 404, 409 (`invitation_already_accepted`) |
| Pré-visualizar convite | `GET /invitations/{token}` | **Público** (sem autenticação) | — | `{ data: { email, role, status, workspace_name, invited_by_name } }` | 200, 404 (`invitation_not_found`) |
| Aceitar convite | `POST /invitations/{token}/accept` | Autenticado (e-mail deve bater), exceto conta da demo (`require_full_account`) | — | `{ data: { workspace_member } }` | 200, 403 (`invitation_email_mismatch`, `demo_action_not_allowed`), 404 (`invitation_not_found`), 409 (`invitation_expired`, `already_member`) |
| Transferir propriedade | `POST .../members/{member_id}/transfer-ownership` | `workspace.transfer_ownership` (só `OWNER`) | — | `{ data: { workspace } }` (`owner_id` atualizado) | 200, 403 (`permission_denied`), 404 (`workspace_not_found`, `member_not_found`), 409 (`cannot_transfer_ownership_to_self`) |

`Alterar papel` e `Remover membro` estavam no esboço original desta seção (Sprint 0), foram adiados na Sprint 4 por dependerem de RBAC (ADR-009), e foram implementados na Sprint 5 sobre `Depends(require_permission(...))` (`docs/07-security.md` §8, `core/authorization.py`). Ambos rejeitam alvo = o próprio chamador (`409 cannot_manage_own_membership` — use `.../members/me` para sair) e um `ADMIN` mirando um `OWNER` (`403 cannot_manage_owner`). `PATCH` nunca aceita `role: "OWNER"` (`422` — só se torna `OWNER` via `Transferir propriedade`, abaixo).

`Transferir propriedade` (Sprint 17.1, M6) promove o membro-alvo a `OWNER` e rebaixa o chamador a `ADMIN` na mesma operação, sincronizando `Workspace.owner_id` — reservada só a `OWNER` (nem `ADMIN` pode, diferente de toda outra ação de gerenciamento de membro desta tabela), já que é a única forma de qualquer membro virar `OWNER` fora da criação do workspace. Adiada desde a Sprint 4/10 (ADR-009/ADR-018), implementada em ADR-036/037.

### 3.1 Aceitar convite é um endpoint global, não aninhado

`POST /invitations/{token}/accept` fica fora de `/workspaces/{workspace_id}/...` deliberadamente: quem aceita ainda não é membro do workspace (não tem como o cliente afirmar um `workspace_id` de forma confiável antes de aceitar), e o token opaco já resolve o workspace correto no servidor — nenhum valor de segurança extra viria de exigir o `workspace_id` na URL também. Mesmo racional de `/auth/*` viver fora de `/users/{id}/...`.

### 3.1.1 Pré-visualizar convite é público, e deliberadamente redundante com `Aceitar`

`GET /invitations/{token}` (Sprint 21.1, M7) não checa expiração/aceite — só resolve o token e devolve metadados de exibição (`email`/`role`/`status`/`workspace_name`/`invited_by_name`), nunca `id`/`workspace_id`/`invited_by_id`. Existe para a tela de aceite montar "fulano convidou você para X como Y" **antes** de a pessoa logar ou criar conta — sem sessão, não há como chamar nenhum outro endpoint desta tabela para obter esse contexto. A validação real (expirado, já aceito, e-mail não bate) permanece só em `Aceitar convite`, não duplicada aqui: `status` no corpo é informativo (permite o frontend mostrar "convite já aceito" sem tentar aceitar), não uma segunda fonte de verdade.

### 3.2 Convite: token em texto plano só na criação

O banco guarda apenas `token_hash` (`SHA-256`, mesmo padrão de `refresh_tokens`) — o valor em texto plano só existe no momento da criação e é devolvido uma única vez em `POST .../invitations`. Substitui o envio por e-mail transacional (fora do escopo de infraestrutura desta sprint, que não inclui um provedor de e-mail): o `OWNER`/`ADMIN` copia o token e o repassa manualmente. Nenhuma listagem subsequente (`GET .../invitations`) o expõe. `POST .../invitations/{invitation_id}/resend` (Sprint 20.1, M7) segue a mesma regra — reemite um convite pendente ou expirado com token/expiração novos (invalidando o link antigo) e devolve o novo token em texto plano pela mesma janela única; rejeita convite já aceito (`409 invitation_already_accepted`).

## 4. Times (`/workspaces/{workspace_id}/teams`)

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../teams` | `ADMIN`+ | `{ name, key }` | `{ data: { team } }` (cria workflow default) | 201, 409 (`key_taken`), 422 |
| Listar | `GET .../teams` | Membro | — | `{ data: [team], meta }` | 200 |
| Detalhe | `GET .../teams/{team_id}` | Membro do time ou `ADMIN`+ | — | `{ data: { team, workflow_states } }` | 200, 403, 404 |
| Atualizar | `PATCH .../teams/{team_id}` | `ADMIN`+ | `{ name? }` | `{ data: { team } }` | 200, 403 |
| Excluir | `DELETE .../teams/{team_id}` | `ADMIN`+ | — | 204 | 204, 403 |
| Adicionar membro | `POST .../teams/{team_id}/members` | `ADMIN`+ | `{ user_id }` | `{ data: { team_member } }` | 201, 403, 409 |
| Remover membro | `DELETE .../teams/{team_id}/members/{user_id}` | `ADMIN`+ | — | 204 | 204, 403 |
| Configurar workflow | `PUT .../teams/{team_id}/workflow-states` | `ADMIN`+ | `{ states: [{ name, category, position }] }` | `{ data: { workflow_states } }` | 200, 409 (`states_in_use`, se remoção afeta issue existente) |

## 5. Issues (`/workspaces/{workspace_id}/issues`)

Implementado na Sprint 7 (`docs/09-decision-log.md` ADR-012 tem o racional completo dos desvios em relação ao esboço original abaixo — o principal sendo o desacoplamento de `Team`/`WorkflowState`, nunca implementados como feature).

**Atualização Sprint 9.2 (ADR-056)**: `status` (enum fixo) virou `status_id` (UUID, FK para um status customizável por workspace — ver §5.1 abaixo). Todo request/response deste recurso que citava `status` abaixo foi atualizado para `status_id`.

**Atualização Sprint 9.4 (ADR-059)**: novo campo `parent_id` (UUID, opcional) modela sub-issues — ver §5.2 abaixo.

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../issues` | `issue.create` (`MEMBER`+) | `{ title, description?, project_id?, parent_id?, status_id?, priority?, assignee_id?, estimate?, due_date?, label_ids? }` | `{ data: { issue } }` (gera `number`/`identifier` sequencial por workspace, ex. `FD-1`) | 201, 401, 403, 404 (`project_not_found`/`issue_not_found`/`workflow_state_not_found`/`label_not_found`, se `project_id`/`parent_id`/`status_id`/algum `label_ids` não pertencem ao workspace), 409 (`invalid_parent_issue`), 422 (`issue_assignee_not_in_workspace`, se `assignee_id` não é membro do workspace) |
| Listar | `GET .../issues?page=&per_page=&status_id=&priority=&project_id=&parent_id=&assignee_id=&creator_id=&q=&sort=` | `issue.read` (qualquer papel) | — | `{ data: [issue], meta }` | 200, 401, 404 |
| Detalhe | `GET .../issues/{issue_id}` | `issue.read` | — | `{ data: { issue } }` | 200, 401, 404 (`issue_not_found`) |
| Atualizar | `PATCH .../issues/{issue_id}` | `issue.update` (`MEMBER`+, sem restrição de posse) | `{ title?, description?, project_id?, parent_id?, status_id?, priority?, assignee_id?, estimate?, due_date? }` + header opcional `If-Match: <version>` | `{ data: { issue } }` | 200, 401, 403, 404 (inclui `workflow_state_not_found`), 409 (`version_conflict`, `invalid_parent_issue`), 422 (`issue_assignee_not_in_workspace`) |
| Excluir | `DELETE .../issues/{issue_id}` | `issue.delete` (Criador da issue **ou** `ADMIN`+ — posse-como-exceção) | — | 204 (soft delete) | 204, 401, 403, 404, 409 (`issue_has_subissues`, se a issue tiver sub-issues vinculadas) |
| Atividade | `GET .../issues/{issue_id}/activity` | `issue.read` | — | `{ data: [activity_log] }` | 200, 401, 404 |

`activity_log` = `{ id, issue_id, actor_id, actor_source, action, field, old_value, new_value, created_at }`. **Mudança de contrato na Sprint 10.4 (ADR-070/ADR-075)**: `actor_id` passou a ser anulável e entrou `actor_source` (`USER` ou `GITHUB`). `GITHUB` é uma mudança de status feita por automação de pull request (§5.4); nela `actor_id` é o membro do workspace que entrou no FlowDesk com a mesma conta do GitHub, ou `null` quando não há esse vínculo. Mudanças feitas por pessoas continuam com `actor_source = USER` e `actor_id` sempre preenchido. O SPA foi atualizado no mesmo conjunto de mudanças; para um cliente externo que tratava `actor_id` como sempre presente, é uma mudança incompatível.

`q` aciona busca textual full-text (índice GIN, §9 de `docs/03-database.md`) sobre título/descrição; se o termo casar com o padrão `FD-\d+` ou um número puro, também compara contra `number` diretamente (busca por identificador). Demais filtros (`status_id`, `priority`, `project_id`, `parent_id`, `assignee_id`, `creator_id`) combinam via AND, valor único por campo (sem OR multi-valor nesta sprint — YAGNI, `CLAUDE.md` §1.6). `sort` aceita `number|-number|created_at|-created_at|updated_at|-updated_at|priority|-priority|due_date|-due_date` (prioridade ordenada por rank semântico — `NO_PRIORITY < LOW < MEDIUM < HIGH < URGENT` —, não alfabeticamente), default `-updated_at`. Paginação **offset-based** (`{ page, per_page, total, total_pages }`, mesmo envelope de Projects/Members/Teams) — desvio deliberado do esboço original (cursor-based); ver ADR-012 Decisão 5.

`status_id` aceita `PATCH` genérico (ao contrário de `Project.status`, que só transiciona via `/archive`/`/restore`): mudança de status de issue é uma ação frequente, e desde a Sprint 9.2 o conjunto de status é dado (não enum), então não há transição inválida a bloquear no código — qualquer status ativo do workspace pode ir para qualquer outro. Omitir `status_id` na criação atribui o status marcado `is_default` do workspace (§5.1).

`label_ids` (ADR-064) aplica as labels na mesma transação da criação, até 20 ids (422 acima disso); ids repetidos contam uma vez. Um id que não pertence ao workspace devolve 404 `label_not_found` e nenhuma issue é criada. Não existe no `PATCH`: depois de criada, labels mudam por `POST`/`DELETE .../issues/{issue_id}/labels`.

`due_date` aceita apenas datas entre `1900-01-01` e `2200-12-31` (422 fora da faixa — proteção contra corrupção de dado por erro de digitação, ADR-055). No `PATCH`, `due_date` segue a semântica padrão de todo campo opcional deste endpoint: **omitir a chave** preserva o valor atual; **enviar `due_date: null` explicitamente** limpa o campo (distinção feita via `model_fields_set` do Pydantic, não apenas `is not None`). `parent_id` (Sprint 9.4) segue a mesma semântica no `PATCH`: omitir preserva o vínculo atual, `parent_id: null` explícito desvincula. Desde a auditoria de 2026-10 (ADR-065), a mesma semântica vale para **todos** os campos anuláveis da issue — `description`, `project_id`, `assignee_id` e `estimate`: `null` explícito limpa o campo (antes era ignorado, e não havia como remover o responsável ou o projeto de uma issue). `title`, `status_id` e `priority` não podem ficar vazios; `null` neles continua sendo ignorado. `assignee_id`, quando não nulo, precisa ser membro do workspace (`422 issue_assignee_not_in_workspace`), tanto no `POST` quanto no `PATCH`.

### Exemplo — criar issue

```json
// POST /workspaces/8c2e.../issues
{
  "title": "Corrigir vazamento de memória no worker",
  "description": "O worker de background acumula memória após 24h em produção.",
  "priority": "HIGH",
  "status_id": "019f6100-...",
  "estimate": 5
}

// 201
{
  "data": {
    "id": "019f6103-...",
    "workspace_id": "8c2e...",
    "project_id": null,
    "identifier": "FD-1",
    "number": 1,
    "title": "Corrigir vazamento de memória no worker",
    "description": "O worker de background acumula memória após 24h em produção.",
    "status_id": "019f6100-...",
    "priority": "HIGH",
    "assignee_id": null,
    "creator_id": "3fa2...",
    "estimate": 5,
    "due_date": null,
    "version": 1,
    "created_at": "2026-07-14T11:24:35Z",
    "updated_at": "2026-07-14T11:24:35Z"
  }
}
```

### Identificador (`FD-{number}`)

Único por **workspace** (não por projeto): `Issue.project_id` é opcional, então "único por projeto" deixaria issues sem projeto sem um escopo claro de unicidade. `number` é um inteiro sequencial gerado atomicamente por `WorkspaceIssueCounter` (`docs/03-database.md` §6.3/§8), nunca reciclado mesmo após soft delete. `identifier` é derivado (`f"FD-{number}"`), não uma coluna própria — `"FD"` é um prefixo fixo (não customizável por workspace nesta sprint): como o identificador só precisa ser único *dentro* do workspace em que é exibido, dois workspaces mostrarem `FD-1` cada um não é uma colisão real, mesmo raciocínio de dois times diferentes usarem o mesmo texto de e-mail em contas distintas.

### Fluxo de criação de issue

```mermaid
sequenceDiagram
    participant C as Cliente
    participant R as Router
    participant Dep as require_permission
    participant S as IssueService
    participant IssueRepo as IssueRepository
    participant ProjectRepo as ProjectRepository
    participant DB as PostgreSQL

    C->>R: POST .../issues { title, project_id?, ... }
    R->>R: valida IssueCreateRequest (Pydantic)
    R->>Dep: Depends(require_permission(Permission.ISSUE_CREATE))
    alt não é membro do workspace
        Dep-->>C: 404 workspace_not_found
    else papel insuficiente (GUEST)
        Dep-->>C: 403 permission_denied
    else autorizado
        Dep-->>S: segue para o service
        opt project_id informado
            S->>ProjectRepo: get_by_id(workspace_id, project_id)
            alt projeto não pertence ao workspace
                ProjectRepo-->>S: None
                S-->>C: 404 project_not_found
            end
        end
        S->>IssueRepo: next_number(workspace_id) — INSERT ... ON CONFLICT DO UPDATE ... RETURNING
        IssueRepo->>DB: número atômico (sem lock explícito)
        S->>IssueRepo: INSERT Issue (status_id=payload.status_id ou o status is_default do workspace)
        S->>IssueRepo: INSERT ActivityLog (issue.created)
        IssueRepo->>DB: commit (boundary controlado pelo service)
        S-->>C: 201 { data: issue }
    end
```

### Atualização com concorrência otimista

```mermaid
sequenceDiagram
    participant C as Cliente
    participant S as IssueService
    participant Repo as IssueRepository

    C->>S: update(issue_id, payload, expected_version=If-Match)
    S->>Repo: get_by_id(workspace_id, issue_id)
    alt não encontrada
        Repo-->>C: 404 issue_not_found
    else If-Match informado e diverge de issue.version
        S-->>C: 409 version_conflict
    else
        loop por campo alterado
            S->>Repo: record_activity(field, old_value, new_value)
        end
        S->>S: issue.version += 1
        S->>Repo: update(issue) — flush via dirty-tracking
        S-->>C: 200 { data: issue }
    end
```

Cada campo alterado gera uma entrada própria em `activity_logs` (`field`/`old_value`/`new_value`) — uma atualização com múltiplos campos gera múltiplas entradas na mesma transação, não uma única entrada agregada (ao contrário de `ProjectActivityLog`/`WorkspaceActivityLog`, que usam `metadata JSONB` livre por evento) — mesmo formato de diff já modelado para `ActivityLog` desde a Sprint 2.

### Exclusão: posse como exceção

`DELETE .../issues/{issue_id}` usa `Depends(require_permission(Permission.ISSUE_READ))` no router (garante só membership do workspace) — a permissão real (`Permission.ISSUE_DELETE`, que está em `OWNERSHIP_OVERRIDE_PERMISSIONS` desde a Sprint 5/ADR-010) é resolvida dentro do `IssueService.delete()`, depois de buscar a issue e conhecer `creator_id`. Um `MEMBER` que não é o criador recebe `403 permission_denied`; o criador ou qualquer `ADMIN`+/`OWNER` pode excluir.

## 5.1 Status de Issue (`/workspaces/{workspace_id}/workflow-states`)

Implementado na Sprint 9.2 (ADR-056, reabre a ADR-035) — reaproveita a tabela `workflow_states`, dormente desde a Sprint 2 em escopo de time (`Team`, nunca reativado), agora escopada diretamente por `workspace_id`. Todo workspace novo nasce com os mesmos 6 status que antes eram o enum fixo (`Backlog`/`Todo`/`In Progress`/`In Review`/`Done`/`Canceled`), semeados por `WorkspaceService.create` — a partir daí, editáveis.

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../workflow-states` | `workflow_state.manage` (`ADMIN`+) | `{ name, category, is_default? }` | `{ data: { workflow_state } }` (`position` = último + 1) | 201, 401, 403, 409 (`workflow_state_name_taken`), 422 |
| Listar | `GET .../workflow-states` | `workflow_state.read` (qualquer papel) | — | `{ data: [workflow_state] }` (ordenado por `position`, sem paginação) | 200, 401 |
| Atualizar | `PATCH .../workflow-states/{state_id}` | `workflow_state.manage` | `{ name?, category?, is_default? }` | `{ data: { workflow_state } }` | 200, 401, 403, 404, 409, 422 |
| Reordenar | `POST .../workflow-states/reorder` | `workflow_state.manage` | `{ ordered_ids: [uuid] }` (lista completa, nova ordem) | `{ data: [workflow_state] }` | 200, 401, 403, 404, 422 (lista incompleta/com repetição) |
| Excluir | `DELETE .../workflow-states/{state_id}?reassign_to_id=` | `workflow_state.manage` | — | 204 | 204, 401, 403, 404, 409 (`workflow_state_has_issues`, `cannot_delete_last_workflow_state`, `invalid_reassign_target`) |

`category` é um enum fixo (`BACKLOG`/`UNSTARTED`/`STARTED`/`COMPLETED`/`CANCELED`) — não editável pelo usuário além dessas 5 opções, usado por agregações internas (ex.: `ProjectRepository.issue_counts`, barra de progresso "concluídas/total" conta `category == COMPLETED`) para não acoplar a uma string de `name` livremente editável. `name` é o texto exibido, único por workspace.

**Exclusão com reatribuição obrigatória**: excluir um status que ainda tem issues vinculadas sem informar `?reassign_to_id=` devolve `409 workflow_state_has_issues` com `details: { issue_count }` — o frontend usa isso para abrir um diálogo "para onde mover estas N issues?" e repetir a chamada com o `reassign_to_id` escolhido, que então reatribui todas as issues daquele status antes de excluí-lo (reatribuição + soft delete na mesma transação). Excluir o único status restante do workspace é sempre bloqueado (`409 cannot_delete_last_workflow_state`, `workspace.view` exige ao menos um). Excluir o status atualmente `is_default` promove automaticamente outro (o de menor `position` entre os remanescentes) a `is_default`, sem exigir passo extra do cliente. Regras de automação do GitHub que miravam o status excluído (§5.4, Sprint 10.4) seguem as issues para o mesmo `reassign_to_id`; sem issues reatribuídas, viram "sem ação".

**Reordenar** aceita a lista completa de IDs ativos do workspace na nova ordem — o service rejeita (`422`) qualquer lista que não seja exatamente o conjunto atual (falta ou sobra um id). Internamente, o service move todas as posições para valores negativos temporários antes de aplicar a ordem final, porque o índice único parcial `(workspace_id, position)` não é `DEFERRABLE` — uma troca direta de posições entre duas linhas violaria a constraint no meio da transação.

## 5.2 Permissões (`/workspaces/{workspace_id}/permission-overrides`)

Implementado na Sprint 9.3 (ADR-058) — meio-termo entre RBAC fixo e cargos arbitrários (ver ADR-056): permissões individualmente ligáveis/desligáveis dentro dos 4 papéis fixos (`OWNER`/`ADMIN`/`MEMBER`/`GUEST`), não uma tabela de cargos nova. `OWNER` nunca aparece na matriz (sempre tem todas as permissões) e três permissões nunca aparecem como linha (`workspace.delete`, `workspace.transfer_ownership`, `workspace.manage_permissions` — exclusivas do OWNER, "`LOCKED_PERMISSIONS`" em `core/authorization.py`).

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Ver matriz | `GET .../permission-overrides` | `workspace.manage_permissions` (`OWNER` apenas) | — | `{ data: [matrix_entry] }` (uma linha por papel × permissão customizável, 3 papéis × 27 permissões) | 200, 401, 403 |
| Alterar uma célula | `PUT .../permission-overrides` | `workspace.manage_permissions` (`OWNER` apenas) | `{ role, permission, granted }` | `{ data: [matrix_entry] }` (matriz inteira recalculada) | 200, 401, 403, 422 (`cannot_override_owner_role`, `locked_permission`) |

`matrix_entry` = `{ permission, role, default, effective, is_override }` — `default` é o valor de `ROLE_PERMISSIONS` sem nenhum override; `effective` já aplica o override do workspace, se houver; `is_override` diz se a célula diverge do padrão (para a UI destacar visualmente). Setar `granted` de volta ao valor de `default` **remove** o override em vez de gravar uma linha redundante — a tabela só guarda desvios reais (`permission_overrides`, `docs/03-database.md` §6.7).

**Gerenciar é exclusivo do OWNER** — mesmo `ADMIN`, que já gerencia membros e status do board, não gerencia a própria régua de permissões (evita um ADMIN se auto-conceder qualquer coisa via toggle, incluindo teoricamente escalar para permissões que a UI de outra forma nunca ofereceria). Uma permissão revogada por override bloqueia a ação **por completo**, inclusive sobre o próprio recurso — se `comment.delete` é desligado para `MEMBER`, um membro deixa de poder excluir até o próprio comentário (a exceção de posse, `docs/07-security.md` §8.5, não é um fallback para permissão explicitamente revogada).

## 5.3 Sub-issues (`parent_id` em `/workspaces/{workspace_id}/issues`)

Implementado na Sprint 9.4 (ADR-059) — sem endpoint próprio: `parent_id` é só mais um campo de `Issue` (criar/atualizar via `POST`/`PATCH .../issues` de §5, listar filhas via `GET .../issues?parent_id=`), mesmo padrão de `project_id`. Limitado a **um único nível de hierarquia** — uma sub-issue não pode ter sub-issues — validado pelo service em toda escrita:

- Vincular `A.parent_id = B` exige que **nem A nem B** já participem de outro vínculo pai/filho: `B` não pode já ser filha de alguém (`B.parent_id` precisa ser `null`) nem já ter filhas (`count_children(B) == 0`); `A` não pode já ter filhas (`count_children(A) == 0` — senão `A` deixaria de ser raiz e sua prole ficaria dois níveis abaixo de `B`). Qualquer violação devolve `409 invalid_parent_issue`.
- `A == B` (auto-referência) também é `409 invalid_parent_issue`.
- Excluir uma issue que ainda tem sub-issues vinculadas é bloqueado: `409 issue_has_subissues` — desvincule (`PATCH` com `parent_id: null` em cada filha) ou exclua as filhas primeiro. Sem reatribuição automática (ao contrário de `workflow_state_has_issues`, §5.1) — o vínculo pai/filho é opcional e reversível por issue, não obrigatório como um status.

Não há campo agregado (`sub_issue_count`) no `IssueResponse` — o cliente que precisa saber quantas/quais sub-issues uma issue tem faz `GET .../issues?parent_id={issue_id}` e lê `meta.total`, mesmo padrão já usado por `ProjectDetailView` para listar as issues de um projeto (Sprint 23.2) — evita uma agregação extra em toda listagem geral de issues só para o caso raro de estar olhando o detalhe de uma.

## 5.4 Integração com GitHub (`/workspaces/{workspace_id}/integrations/github`)

Implementado na Sprint 10.1 (ADR-068/ADR-072). Conecta instalações de um GitHub App ao workspace; vínculo de PRs e automação de status chegam nas Sprints 10.3/10.4. Fluxo e defesas em `docs/07-security.md` §17.

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Ver integração | `GET .../integrations/github` | `workspace.manage_integrations` (`ADMIN`+) | — | `{ data: { configured, installations: [installation] } }` | 200, 401, 403, 404 |
| Iniciar conexão | `POST .../integrations/github/connect` | `workspace.manage_integrations` | — | `{ data: { install_url } }` + cookie `github_connect_state` (`HttpOnly`, `SameSite=Lax`, `Path=/api/v1/integrations/github`, 10 min) | 200, 401, 403, 404, 422 (`github_integration_not_configured`) |
| Desconectar | `DELETE .../integrations/github/installations/{installation_id}` | `workspace.manage_integrations` | — | — | 204, 401, 403, 404 (`github_installation_not_found`) |
| Ver regras de automação | `GET .../integrations/github/automations` | `workspace.manage_integrations` | — | `{ data: [automation] }` (sempre os 4 eventos) | 200, 401, 403, 404 |
| Alterar uma regra | `PUT .../integrations/github/automations` | `workspace.manage_integrations` | `{ event, target_state_id }` (`null` = sem ação) | `{ data: [automation] }` (as 4 regras) | 200, 401, 403, 404 (`workflow_state_not_found`, status de outro workspace ou excluído), 422 |
| Retorno do GitHub | `GET /integrations/github/setup` | Nenhuma (identidade vem do `state` + cookie) | `state`, `code`, `installation_id`, `setup_action` (query, enviados pelo GitHub) | 302 para `{FRONTEND_BASE_URL}/integrations/github/callback` (erro: `?error={code}`) | 302 |

`installation` = `{ id, installation_id, account_login, account_type, connected_by_id, suspended_at, created_at }` — `id` é o UUID do FlowDesk (usado no `DELETE`), `installation_id` é o id numérico do GitHub. `configured: false` indica que o GitHub App não está configurado neste ambiente (`GITHUB_APP_*` ausentes); a listagem continua respondendo 200, só o `connect` recusa.

`automation` = `{ event, target_state_id }`, com `event` em `PR_DRAFT` (aberto como rascunho ou convertido em rascunho), `PR_OPEN` (aberto, reaberto ou pronto para revisão), `PR_MERGED` (fechado com merge) e `PR_CLOSED` (fechado sem merge) — Sprint 10.4 (ADR-070/ADR-075). As regras são gravadas na primeira conexão com os defaults pela posição no board: primeiro status `STARTED` para rascunho, último `STARTED` para PR aberto, primeiro `COMPLETED` para merge, nada para fechado sem merge. Reconectar não sobrescreve regras já editadas. Excluir um status reaponta as regras que miravam nele para o mesmo destino das issues reatribuídas, ou deixa "sem ação" quando não havia issues (§5.1).

`connect` não redireciona: devolve a URL para o SPA navegar até ela, porque uma navegação de página inteira não levaria o access token, que só existe em memória (`CLAUDE.md` §11). `GET /integrations/github/setup` é o "Callback URL" do GitHub App (com "Request user authorization (OAuth) during installation" ligado) e, como os callbacks do login social (§2), nunca responde com o envelope JSON: sucesso e erro terminam em `302` para a SPA, que mostra o resultado (`GitHubCallbackPage`). Fica fora de `/workspaces/{workspace_id}` porque o GitHub não conhece o workspace; ele sai do `state` gravado no servidor, nunca da URL. Reconectar uma instalação que já pertence ao próprio workspace (o GitHub manda `setup_action=update` quando o dono só muda os repositórios) atualiza a linha existente em vez de duplicar.

### Webhook do GitHub (`POST /webhooks/github`)

Implementado na Sprint 10.2 (ADR-069/ADR-073). Recebe as entregas do GitHub App; é o "Webhook URL" do app.

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Receber entrega | `POST /webhooks/github` | HMAC-SHA256 do corpo com `GITHUB_WEBHOOK_SECRET`, em `X-Hub-Signature-256` | corpo JSON do GitHub + `X-GitHub-Event`, `X-GitHub-Delivery` | `{ data: { outcome, duplicate } }` | 200, 401 (`invalid_webhook_signature`), 422 (`github_webhook_payload_too_large`, `invalid_webhook_payload`), 429 |

`outcome` é `PROCESSED` (o FlowDesk agiu sobre o evento) ou `IGNORED` (assinatura válida, mas nada a fazer). `duplicate: true` indica que esse `X-GitHub-Delivery` já tinha sido recebido: a resposta repete o `outcome` da primeira vez e nenhum efeito é reaplicado. Evento válido que não interessa responde **200**, nunca 4xx — um 4xx faria o GitHub marcar a entrega como falha sem nenhum benefício. Só assinatura inválida (401), corpo grande demais ou cabeçalhos/corpo fora do formato (422) são erro.

Efeitos nesta sprint, sempre para uma instalação conectada a algum workspace (instalação desconhecida → `IGNORED`):

| Evento (`X-GitHub-Event`) | `action` | Efeito |
|---|---|---|
| `installation` | `deleted` | desconecta a instalação do workspace (soft delete) |
| `installation` | `suspend` / `unsuspend` | preenche / limpa `suspended_at` |
| `installation` | outras (`created`, `new_permissions_accepted`...) | `IGNORED` — a conexão só nasce pelo fluxo de §5.4 |
| `installation_repositories` | qualquer | só registrado (`PROCESSED`, sem efeito) |
| `pull_request` | `opened`, `reopened`, `edited`, `ready_for_review`, `converted_to_draft`, `closed` | sincroniza os vínculos PR ↔ issue (§5.5, Sprint 10.3) e aplica a regra de automação da situação do PR (Sprint 10.4): a todas as issues citadas quando o PR muda de situação, só às recém-citadas em `edited`; issues `COMPLETED`/`CANCELED` nunca são movidas; demais ações → `IGNORED` |
| qualquer outro (`ping`, `issues`...) | — | `IGNORED` |

Ordem de checagem: tamanho do corpo (antes de ler tudo, por streaming) → assinatura → cabeçalhos e JSON → idempotência → efeito. Nada do corpo é interpretado antes de a assinatura ser validada. Fica fora de `/workspaces/{workspace_id}` e sem JWT pelo mesmo motivo do retorno de instalação: o GitHub não conhece o workspace; ele sai do `installation.id` do corpo já verificado (`docs/07-security.md` §18).

## 5.5 Pull requests vinculados (`/workspaces/{workspace_id}/issues/{issue_id}/github-links`)

Implementado na Sprint 10.3 (ADR-070/ADR-074). Um PR é vinculado a toda issue **ativa do workspace da instalação** cujo identificador (`FD-<n>`, sem diferenciar maiúsculas, com fronteira de palavra, até 9 dígitos) aparece na branch de origem, no título ou no corpo do PR. Os vínculos são mantidos pelo webhook (§5.4): cada evento tratado deixa o conjunto de vínculos do PR igual às issues que ele cita naquele momento — cria os novos, atualiza título/estado dos que continuam, remove os de issues que deixaram de ser citadas ou foram excluídas. Não há escrita pela API.

| Ação | Endpoint | Autorização | Response | Códigos |
|---|---|---|---|---|
| Listar PRs da issue | `GET .../issues/{issue_id}/github-links` | `issue.read` | `{ data: [pull_request_link] }`, mais recente primeiro | 200, 401, 403, 404 (`issue_not_found`) |

`pull_request_link` = `{ id, repository_full_name, pr_number, pr_url, pr_title, pr_state, author_login, head_branch, pr_updated_at }`. `pr_state` é `OPEN`, `DRAFT`, `MERGED` ou `CLOSED` (fechado sem merge), derivado do PR e não da ação do evento. Os campos são cópias do último evento aplicado; a UI não chama o GitHub.

Regras do lado do webhook: um evento cujo `pull_request.updated_at` é mais antigo que o já aplicado é ignorado (`reason = stale_event` — o GitHub não garante ordem de entrega); um PR que não cita nenhuma issue ativa e não tinha vínculos é ignorado (`no_issue_reference`); no máximo 50 identificadores distintos por PR são considerados.

## 6. Comentários (`/workspaces/{workspace_id}/issues/{issue_id}/comments`)

Implementado na Sprint 8 (`docs/09-decision-log.md` ADR-013 tem o racional completo dos desvios em relação ao esboço original acima).

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../issues/{issue_id}/comments` | `comment.create` (`MEMBER`+, incl. `GUEST`) | `{ body }` | `{ data: { comment } }` | 201, 401, 403, 404 (`issue_not_found`), 422 |
| Listar | `GET .../issues/{issue_id}/comments?page=&per_page=` | `issue.read` (qualquer papel) | — | `{ data: [comment], meta }` | 200, 401, 404 |
| Atualizar | `PATCH /workspaces/{workspace_id}/comments/{comment_id}` | `comment.update` (Autor **ou** `ADMIN`+ — posse-como-exceção) | `{ body }` | `{ data: { comment } }` | 200, 401, 403, 404, 422 |
| Excluir | `DELETE /workspaces/{workspace_id}/comments/{comment_id}` | `comment.delete` (Autor **ou** `ADMIN`+) | — | 204 | 204, 401, 403, 404 |

`PATCH`/`DELETE` não são aninhados sob `.../issues/{issue_id}` — o próprio `comment_id` se autoidentifica, mesma assimetria de path já aceita por `invitations_router` (ADR-009, Decisão 6); a permissão de posse é resolvida dentro do service (não no `Depends` da rota), mesmo padrão de `issue.delete` (ADR-012, Decisão 6). Paginação **offset-based** (`{ page, per_page, total, total_pages }`), não cursor como o esboço original sugeria — mesmo racional de Issues (ADR-012, Decisão 5): volume de comentários por issue é pequeno o suficiente para nunca tornar `OFFSET` custoso.

`mentioned_user_ids` no response é derivado das menções `@local-part-do-email` detectadas no `body` (ex.: `@joao.silva`, casando com `joao.silva@empresa.com`) — ver ADR-013 para o racional completo da sintaxe de menção e por que nenhuma notificação é disparada ainda nesta sprint (detecção/armazenamento são o escopo; envio fica para a sprint de notificações). Toda mutação de comentário (criação, edição, exclusão) gera uma entrada na `ActivityLog` da **Issue-mãe** — comentários não têm timeline própria.

## 7. Labels (`/workspaces/{workspace_id}/labels`)

Implementado na Sprint 8 (ADR-013).

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../labels` | `label.create` (`MEMBER`+, incl. `GUEST`) | `{ name, color, description? }` | `{ data: { label } }` | 201, 401, 403, 409 (`label_name_taken`), 422 |
| Listar | `GET .../labels` | `label.read` (qualquer papel) | — | `{ data: [label] }` (sem paginação — coleção pequena por workspace) | 200, 401 |
| Detalhe | `GET .../labels/{label_id}` | `label.read` | — | `{ data: { label } }` | 200, 401, 404 |
| Atualizar | `PATCH .../labels/{label_id}` | `label.update` (`ADMIN`+, sem posse-como-exceção) | `{ name?, color?, description? }` | `{ data: { label } }` | 200, 401, 403, 404, 409, 422 |
| Excluir | `DELETE .../labels/{label_id}` | `label.delete` (`ADMIN`+) | — | 204 (desvincula de issues via `ON DELETE CASCADE` em `issue_labels`) | 204, 401, 403, 404 |

`color` é validado como hex (`^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$`, `core/validators.py::validate_hex_color` — extraído de `Project` na Sprint 6 para reuso entre as duas features, ver ADR-013). `description` é opcional, até 280 caracteres. Diferente de comentário/anexo, editar ou excluir uma label **não** tem posse-como-exceção — só `ADMIN`+, por ser um recurso compartilhado do workspace, não de quem a criou (ADR-013). Desde a Sprint 19.1, `LabelResponse` (nos endpoints de Labels do workspace: criar/listar/detalhe/atualizar) carrega `issue_count` — nº de issues não deletadas que carregam a label, calculado por **uma** agregação por página (nunca N+1). Na listagem de labels *de uma issue* (`.../issues/{id}/labels`, abaixo) o mesmo schema é reusado como chips e `issue_count` fica `0` (ali a contagem global de uso não é exibida). Ver ADR-049.

### Labels de uma issue (`/workspaces/{workspace_id}/issues/{issue_id}/labels`)

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Listar | `GET .../issues/{issue_id}/labels` | `issue.read` | — | `{ data: [label] }` | 200, 401, 404 |
| Aplicar | `POST .../issues/{issue_id}/labels` | `issue.update` (`MEMBER`+) | `{ label_id }` | `{ data: { label } }` | 201, 401, 403, 404, 422 |
| Remover | `DELETE .../issues/{issue_id}/labels/{label_id}` | `issue.update` | — | 204 | 204, 401, 403, 404 |

Aplicar/remover uma label de uma issue gera `label.added`/`label.removed` na `ActivityLog` da issue (não em `LabelActivityLog`, que audita só o ciclo de vida do próprio Label — ver `docs/03-database.md` §6.4).

## 8. Anexos (`/workspaces/{workspace_id}/issues/{issue_id}/attachments`)

Implementado na Sprint 8 (ADR-013). Só suporta anexar a uma **Issue** nesta sprint — `Attachment.comment_id` já modela um alvo alternativo (polimorfismo pré-existente desde a Sprint 2), mas anexar diretamente a um comentário fica para quando o enunciado pedir (ver ADR-013, "Impacto futuro").

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Enviar | `POST .../issues/{issue_id}/attachments` | `attachment.create` (`MEMBER`+, incl. `GUEST`) | `multipart/form-data`, campo `file` | `{ data: { attachment } }` | 201, 401, 403, 404 (`issue_not_found`), 422 (`attachment_too_large`, `attachment_type_not_allowed`) |
| Listar | `GET .../issues/{issue_id}/attachments` | `issue.read` | — | `{ data: [attachment] }` | 200, 401, 404 |
| Baixar | `GET /workspaces/{workspace_id}/attachments/{attachment_id}` | `issue.read` | — | binário (`FileResponse`, `Content-Type` original) | 200, 401, 404 (`attachment_not_found`) |
| Excluir | `DELETE /workspaces/{workspace_id}/attachments/{attachment_id}` | `attachment.delete` (Uploader **ou** `ADMIN`+ — posse-como-exceção) | — | 204 | 204, 401, 403, 404 |

Teto de 10 MB por arquivo e lista branca de `Content-Type` (imagens comuns + PDF + texto — não extensão de arquivo, facilmente forjável), ambos configuráveis via `Settings` (`core/config.py`). O download não é um link estático: como o access token só existe em memória no frontend (`CLAUDE.md` §11, nunca `localStorage`/cookie), o cliente busca o arquivo via `httpClient` autenticado (`responseType: "blob"`) e dispara o download client-side — uma âncora HTML apontando direto para a rota não carregaria o header `Authorization`.

`storage_key` é um ponteiro opaco (nunca exposto na API) para o `StorageProvider` configurado; `storage_provider` no response identifica qual implementação persistiu o arquivo (`"local"` nesta sprint — `core/storage.py::LocalStorageProvider`, disco local sob `var/uploads/`). Ver ADR-013 para o racional completo do ponto de extensão para S3/blob storage equivalente no futuro.

## 9. Projetos (`/workspaces/{workspace_id}/projects`)

Implementado na Sprint 6 (`docs/09-decision-log.md` ADR-011 tem o racional de cada decisão desta feature). Ciclos (`/teams/{team_id}/cycles`) e o join `Project ↔ Team` continuam pós-MVP — ver Sprint 8 em `docs/08-roadmap.md`.

| Ação | Endpoint | Autorização | Request | Response | Códigos |
|---|---|---|---|---|---|
| Criar | `POST .../projects` | `project.create` (`OWNER`/`ADMIN`) | `{ name, slug?, key?, description?, icon?, color?, target_date?, lead_id? }` | `{ data: { project } }` — `slug`/`key` omitidos são gerados a partir de `name` | 201, 401, 403, 404, 409 (`project_name_taken`, `project_slug_taken`, `project_key_taken`), 422 |
| Listar | `GET .../projects?page=&per_page=&search=&status=&sort=` | `project.read` (qualquer papel) | — | `{ data: [project], meta }` | 200, 401, 404 |
| Detalhe | `GET .../projects/{project_id}` | `project.read` | — | `{ data: { project } }` | 200, 401, 404 (`project_not_found`) |
| Atualizar | `PATCH .../projects/{project_id}` | `project.update` (`OWNER`/`ADMIN`) | `{ name?, slug?, key?, description?, icon?, color?, target_date?, lead_id? }` — **sem** `status` | `{ data: { project } }` | 200, 401, 403, 404, 409 (`project_name_taken`, `project_slug_taken`, `project_key_taken`), 422 |
| Arquivar | `POST .../projects/{project_id}/archive` | `project.update` | — | `{ data: { project } }` (`status: "ARCHIVED"`) | 200, 401, 403, 404, 409 (`project_already_archived`) |
| Restaurar | `POST .../projects/{project_id}/restore` | `project.update` | — | `{ data: { project } }` (`status: "ACTIVE"`) | 200, 401, 403, 404, 409 (`project_not_archived`) |
| Adicionar membro | `POST .../projects/{project_id}/members` | `project.update` (`OWNER`/`ADMIN`) | `{ user_id }` | `{ data: { project } }` (`member_ids` atualizado) | 201, 401, 403, 404 (`project_not_found`), 422 (`project_member_not_in_workspace`) |
| Remover membro | `DELETE .../projects/{project_id}/members/{user_id}` | `project.update` | — | `{ data: { project } }` (`member_ids` atualizado) | 200, 401, 403, 404 |
| Excluir | `DELETE .../projects/{project_id}` | `project.delete` (`OWNER`/`ADMIN`) | — | 204 (soft delete) | 204, 401, 403, 404, 409 (`project_has_active_issues`) |

`key` é uma sigla decorativa de 2–4 letras maiúsculas (validada `^[A-Z]{2,4}$`), exibida no card do projeto — **sem** relação com o identificador `FD-{n}` de uma Issue (esse é workspace-scoped, `docs/03-database.md` §8). Omitida, é derivada de `name` (iniciais/prefixo); única por workspace (`project_key_taken` em colisão), mesmo tratamento de `slug`. `ProjectResponse` carrega, além dos campos persistidos, três agregados calculados: `member_ids` (lista de `user_id` vinculados via `project_members`), `issue_count` (total de issues não deletadas do projeto) e `done_issue_count` (issues em `DONE`) — suficientes para a barra de progresso "concluídas/total" do frontend. As duas contagens vêm de **uma** agregação por página (nunca N+1). **Membership de projeto (`project_members`) é informativa** (avatares no card, "meus projetos"), **não** controle de acesso: adicionar/remover membro reusa a permissão `project.update` (a mesma do `PATCH`), o alvo precisa já ser membro do workspace (`422 project_member_not_in_workspace`), e adicionar duas vezes o mesmo usuário é idempotente (não erra). Ver ADR-049.

`status` nunca é aceito pelo `PATCH` genérico — a única forma de transicionar é `.../archive`/`.../restore`, cada um idempotency-guarded (arquivar um projeto já arquivado, ou restaurar um que não está arquivado, é `409`, nunca um no-op silencioso), para que toda mudança de estado seja intencional e auditável via `project_activity_logs`. Arquivar/restaurar/atualizar reaproveitam a mesma permissão `project.update` — não existe uma permissão dedicada para arquivar, já que quem pode editar um projeto é exatamente quem pode transicionar seu status. Não há ownership override para Projetos (ao contrário de Comentários/Issues, `docs/07-security.md` §8.5): qualquer `OWNER`/`ADMIN` gerencia qualquer projeto do workspace, não só os que criou.

### Exemplo — criar projeto

```json
// POST /workspaces/8c2e.../projects
{
  "name": "Migração de Infraestrutura",
  "description": "Mover workloads para o novo cluster.",
  "icon": "🚀",
  "color": "#4F46E5",
  "target_date": "2026-09-30"
}

// 201
{
  "data": {
    "id": "0197a1e4-...",
    "workspace_id": "8c2e...",
    "name": "Migração de Infraestrutura",
    "slug": "migracao-de-infraestrutura",
    "key": "MI",
    "description": "Mover workloads para o novo cluster.",
    "icon": "🚀",
    "color": "#4F46E5",
    "status": "ACTIVE",
    "target_date": "2026-09-30",
    "lead_id": null,
    "created_by": "3fa2...",
    "member_ids": [],
    "issue_count": 0,
    "done_issue_count": 0,
    "created_at": "2026-07-13T19:00:00Z",
    "updated_at": "2026-07-13T19:00:00Z"
  }
}
```

### Exemplo — listar projetos

```json
// GET /workspaces/8c2e.../projects?status=ACTIVE&sort=-created_at&page=1&per_page=20
{
  "data": [
    { "id": "0197a1e4-...", "name": "Migração de Infraestrutura", "slug": "migracao-de-infraestrutura", "status": "ACTIVE", "...": "..." }
  ],
  "meta": { "page": 1, "per_page": 20, "total": 6, "total_pages": 1 }
}
```

`search` faz `ILIKE '%termo%'` case-insensitive sobre `name` (sem índice GIN dedicado — volume esperado de projetos por workspace não justifica, ao contrário da busca full-text de Issues, RF-ISSUE-09). `status` filtra por igualdade exata (`ACTIVE`/`ARCHIVED`). `sort` aceita `name|-name|created_at|-created_at|updated_at|-updated_at|target_date|-target_date`, default `-created_at`. Paginação offset-based (`docs/03-database.md` §1) — mesmo raciocínio de `members`/`teams`: um workspace tem dezenas, não milhares, de projetos.

### Fluxo de criação de projeto

```mermaid
sequenceDiagram
    participant C as Cliente
    participant R as Router
    participant Dep as require_permission
    participant S as ProjectService
    participant Repo as ProjectRepository
    participant DB as PostgreSQL

    C->>R: POST .../projects { name, slug?, ... }
    R->>R: valida ProjectCreateRequest (Pydantic)
    R->>Dep: Depends(require_permission(Permission.PROJECT_CREATE))
    alt não é membro do workspace
        Dep-->>C: 404 workspace_not_found
    else papel insuficiente (não OWNER/ADMIN)
        Dep-->>C: 403 permission_denied
    else autorizado
        Dep-->>S: WorkspaceMember do chamador
        S->>S: valida nome (2-100, trim); gera slug se ausente (core/slug.py)
        S->>Repo: nome já em uso? (case-insensitive, workspace_id)
        alt nome em uso
            Repo-->>S: conflito
            S-->>C: 409 project_name_taken
        else slug em uso (retry com sufixo aleatório, até 5x)
            Repo-->>S: conflito
            S-->>C: 409 project_slug_taken
        else livre
            S->>Repo: INSERT Project (status=ACTIVE)
            S->>Repo: INSERT ProjectActivityLog (project.created)
            Repo->>DB: commit (boundary controlado pelo service)
            S-->>C: 201 { data: project }
        end
    end
```

### Transições de estado (arquivar/restaurar/excluir)

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: criação (POST .../projects)
    ACTIVE --> ARCHIVED: POST .../archive
    ARCHIVED --> ACTIVE: POST .../restore
    ACTIVE --> ACTIVE: POST .../restore (não está arquivado) -> 409 project_not_archived
    ARCHIVED --> ARCHIVED: POST .../archive (já arquivado) -> 409 project_already_archived

    ACTIVE --> Excluido: DELETE (sem issues ativas)
    ARCHIVED --> Excluido: DELETE (sem issues ativas)
    ACTIVE --> ACTIVE: DELETE (com issues ativas) -> 409 project_has_active_issues
    ARCHIVED --> ARCHIVED: DELETE (com issues ativas) -> 409 project_has_active_issues
    Excluido --> [*]: 204 (soft delete, deleted_at)
```

`DELETE` é bloqueado enquanto o projeto tiver Issues ativas (não soft-deletadas) apontando para ele via `project_id` — espelha, na camada de service, a mesma política já declarada na FK `issues.project_id → projects.id` (`ON DELETE RESTRICT`), que soft delete não aciona (`docs/09-decision-log.md` ADR-011).

## 10. Notificações (`/notifications`)

Implementado na Sprint 9 fase 1 (`docs/09-decision-log.md` ADR-017) e consumido pelo frontend desde a Sprint 10 (`TopbarNotifications`) e Sprint 12.6 (`RecentActivityWidget` do Dashboard) — o rótulo "pós-MVP" que este título carregava foi removido por não refletir mais o estado real da feature.

| Ação | Endpoint | Autorização | Response | Códigos |
|---|---|---|---|---|
| Listar | `GET /notifications?read=&page=&per_page=` | Dono do recurso (usuário autenticado, implícito) | `{ data: [notification], meta }` | 200 |
| Marcar como lida | `PATCH /notifications/{id}` | Dono do recurso | `{ data: { notification } }` | 200, 403, 404 |
| Marcar todas como lidas | `POST /notifications/mark-all-read` | Dono do recurso (usuário autenticado, implícito) | — | 204 |

Paginação **offset-based** (`{ page, per_page, total, total_pages }`, mesmo envelope de Projects/Members/Teams) — a implementação real (`features/notifications/router.py`) nunca seguiu a regra geral de §1 (que classifica `notifications` como candidata a cursor-based por volume); divergência não percebida até a auditoria de gap do M4 (ADR-027) porque nenhuma sprint revisitou esta seção desde a criação. Documentado aqui como o contrato real e definitivo — migrar para cursor-based fica como candidato futuro (`docs/08-roadmap.md`, "Sprint 15+") caso o volume por usuário algum dia justifique, não antecipado sem esse gatilho (`CLAUDE.md` §1.6).

## 11. Erros — catálogo de `code` (não exaustivo, cresce por feature)

`invalid_credentials`, `email_already_registered`, `invalid_refresh_token`, `invalid_password_reset_token`, `invalid_token`, `oauth_authentication_failed`, `oauth_provider_not_configured`, `oauth_email_already_registered`, `workspace_not_found`, `slug_taken`, `already_member`, `invitation_already_pending`, `invitation_not_found`, `invitation_expired`, `invitation_email_mismatch`, `sole_owner_cannot_leave`, `member_not_found`, `cannot_manage_own_membership`, `cannot_manage_owner`, `cannot_transfer_ownership_to_self`, `key_taken`, `name_taken`, `team_not_found`, `issue_not_found`, `version_conflict`, `permission_denied`, `rate_limited`, `validation_error`, `project_not_found`, `project_slug_taken`, `project_name_taken`, `project_already_archived`, `project_not_archived`, `project_has_active_issues`, `comment_not_found`, `label_not_found`, `label_name_taken`, `attachment_not_found`, `attachment_too_large`, `attachment_type_not_allowed`, `notification_not_found`, `workflow_state_not_found`, `workflow_state_name_taken`, `workflow_state_has_issues`, `cannot_delete_last_workflow_state`, `invalid_reassign_target`, `cannot_override_owner_role`, `locked_permission`, `invalid_parent_issue`, `issue_has_subissues`, `issue_assignee_not_in_workspace`, `cannot_grant_role_above_own`, `github_integration_not_configured`, `github_connect_state_invalid`, `github_authorization_failed`, `github_installation_pending_approval`, `github_installation_not_accessible`, `github_installation_already_connected`, `github_installation_not_found`, `invalid_webhook_signature`, `github_webhook_payload_too_large`, `invalid_webhook_payload`, `demo_action_not_allowed`, `demo_capacity_reached`.

`comment_not_found` (404), `label_not_found` (404), `label_name_taken` (409, unicidade por workspace), `attachment_not_found` (404), `attachment_too_large`/`attachment_type_not_allowed` (422, validados antes da persistência) são novos na Sprint 8 (§6–8, ADR-013). O esboço original deste catálogo já reservava `name_taken` genérico para labels; `label_name_taken` o substitui com um `code` específico por feature, mesmo padrão já usado por `project_name_taken` na Sprint 6 (evita que o cliente precise inferir o recurso a partir só do `code` genérico).

`project_not_found` (404), `project_slug_taken`/`project_name_taken` (409, unicidade por workspace), `project_already_archived`/`project_not_archived` (409, transição de estado idempotency-guarded) e `project_has_active_issues` (409, exclusão bloqueada) são novos na Sprint 6 (§9).

`issue_not_found` (404) e `version_conflict` (409, `If-Match` divergente) são efetivamente implementados na Sprint 7 (§5) — ambos já estavam reservados neste catálogo desde o esboço original da Sprint 0/2, sem uso até agora. `team_not_found` permanece reservado, sem uso: seria acionado por uma futura feature de Team (ainda sem service/router, ver ADR-012), não por Issues, que não depende mais de `team_id`. `invalid_status_transition` (também reservado desde o esboço original) permanece **não implementado** — mesmo com status agora customizável por workspace (Sprint 9.2/ADR-056), não há grafo de transição configurável (nenhuma regra de negócio bloqueia mudar para qualquer outro status ativo); o código volta ao catálogo se/quando um workflow configurável (com transições restritas) for implementado.

`workflow_state_not_found` (404), `workflow_state_name_taken` (409, unicidade por workspace), `workflow_state_has_issues` (409, exclusão bloqueada até reatribuição — carrega `details: { issue_count }`), `cannot_delete_last_workflow_state` (409) e `invalid_reassign_target` (409, `reassign_to_id` inválido/igual ao próprio status) são novos na Sprint 9.2 (§5.1, ADR-056).

`cannot_override_owner_role` (422, tentativa de customizar o papel `OWNER`) e `locked_permission` (422, tentativa de conceder/revogar uma das três permissões exclusivas do OWNER) são novos na Sprint 9.3 (§5.2, ADR-058).

`invalid_parent_issue` (409, auto-referência ou violação de "só um nível de sub-issues") e `issue_has_subissues` (409, exclusão bloqueada até desvincular/excluir as sub-issues) são novos na Sprint 9.4 (§5.3, ADR-059).

`invalid_webhook_signature` (401: assinatura ausente, malformada ou divergente, ou nenhum segredo configurado no ambiente), `github_webhook_payload_too_large` (422, corpo acima de `GITHUB_WEBHOOK_MAX_BODY_BYTES`; 422 e não 413 porque a hierarquia de exceções não tem 413, mesmo caso de `attachment_too_large`) e `invalid_webhook_payload` (422, assinatura válida mas sem `X-GitHub-Event`/`X-GitHub-Delivery` ou com corpo fora do JSON esperado) são novos na Sprint 10.2 (webhook do GitHub, ADR-073).

`github_integration_not_configured` (422) e `github_installation_not_found` (404) são novos na Sprint 10.1 (§5.4, ADR-068) e aparecem no envelope JSON. Os outros cinco só aparecem como `?error=<code>` no redirect de `GET /integrations/github/setup`: `github_connect_state_invalid` (401, `state` ausente, expirado, já usado ou sem o cookie do navegador que iniciou), `github_authorization_failed` (401, `code` ou `installation_id` ausente/malformado, ou falha ao falar com o GitHub), `github_installation_pending_approval` (422, o GitHub devolveu `setup_action=request` e a instalação espera um dono da organização), `github_installation_not_accessible` (403, a conta do GitHub autorizada não enxerga a instalação) e `github_installation_already_connected` (409, a instalação já pertence a outro workspace). `permission_denied`/`workspace_not_found` também podem aparecer nesse redirect, quando quem iniciou perdeu a permissão ou o acesso ao workspace antes de voltar.

`demo_action_not_allowed` (403) é novo na Sprint 11.1 (§3, ADR-078): ação que o sandbox da demo pública não executa, seja qual for o papel. Subclasse de `PermissionDeniedError`, com `code` próprio.

`member_not_found` (404), `cannot_manage_own_membership` (409) e `cannot_manage_owner` (403) são novos na Sprint 5 (`PATCH`/`DELETE .../members/{member_id}`) — ver `docs/07-security.md` §8.4.

`notification_not_found` (404) é implementado desde a Sprint 9 fase 1 (`features/notifications/exceptions.py`) mas nunca havia sido adicionado a este catálogo nem à tabela de §10 — corrigido na auditoria de gap do M4 (ADR-027).

`invalid_token` (401) cobre qualquer falha de validação do access token Bearer em rota protegida — ausente, malformado, expirado, ou apontando para um usuário que não existe mais (inclusive soft-deleted). Deliberadamente um único código para todo esse espectro, mesmo racional anti-enumeration do `invalid_credentials` — ver `docs/07-security.md` §10 e ADR-008.

`oauth_authentication_failed` (401) e `oauth_provider_not_configured` (404) são novos no login social (§2, ADR-061). O primeiro cobre todo o espectro de falha do handshake OAuth (`state` ausente/divergente do cookie, provedor retornou `error=`, troca de `code` por token falhou, perfil do provedor veio incompleto) com um único código, mesmo racional anti-enumeration de `invalid_refresh_token`; o segundo sinaliza um provedor sem `client_id` configurado neste ambiente (erro de operação, não do usuário). `oauth_email_already_registered` (409, ADR-066) indica que já existe uma conta **com senha** para o e-mail verificado pelo provedor — o vínculo automático é recusado e a pessoa precisa entrar com e-mail e senha. Só aparecem como `?error=<code>` no redirect de `GET /auth/{provider}/{login,callback}` para a SPA — nunca no envelope JSON padrão (ver nota em §2).

`workspace_not_found` (404) cobre tanto workspace inexistente quanto workspace existente do qual o chamador não é membro (`docs/09-decision-log.md` ADR-009). `invitation_expired` (409, não 400 como o esboço original da Sprint 0 sugeria) cobre tanto convite expirado quanto já aceito — ambos "não pode mais ser usado"; ver ADR-009.

Todo novo `code` introduzido em uma feature deve ser adicionado a este catálogo no mesmo PR (regra também em `CLAUDE.md` §17).

`demo_capacity_reached` (429) é novo na Sprint 11.2 (§2.2, ADR-078): o teto de sandboxes ativos da demo foi atingido, ou a demo está desligada (`DEMO_MAX_ACTIVE_SANDBOXES=0`). Subclasse de `RateLimitedError`; o visitante deve tentar de novo mais tarde.
