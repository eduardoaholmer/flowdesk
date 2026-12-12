# 07 — Segurança

## 1. JWT (Access Token)

- Algoritmo `RS256` (par de chaves assimétrico), vida útil **15 minutos**. Curto de propósito: se um access token vazar (XSS, log acidental), a janela de exploração é pequena; a curta duração é o motivo pelo qual o refresh token existe (renovar sem forçar login a cada 15 min).
- Claims: `sub` (user_id), `iat`, `exp`, `jti` (identificador único do token, usado para blocklist pontual em Redis no caso raro de precisar revogar um access token específico antes da expiração — ex.: usuário reporta comprometimento). O `jti` já é gerado e está presente em todo token emitido (Sprint 3); a checagem ativa contra uma blocklist em Redis **não** está implementada ainda — logout hoje revoga a sessão/refresh token, e o access token remanescente expira sozinho em até 15 min, trade-off aceito explicitamente (ver ADR-008; **reafirmado** na auditoria completa da Sprint 14.6, ADR-032 — decisão explícita do usuário de manter, não implementar).
- Nunca embute papel/permissão (ver `docs/06-backend.md` §7) — permissão é sempre revalidada contra o banco a cada requisição.
- Transportado via header `Authorization: Bearer`, nunca em query string (evita vazamento via log de acesso/proxy).

## 2. Refresh Token

- Token opaco (não JWT), alta entropia, gerado com `secrets.token_urlsafe(32)`. O que é armazenado no banco é o **hash** do token (SHA-256), nunca o valor em texto plano — se o banco vazar, os tokens não são diretamente utilizáveis.
- Vida útil 30 dias, renovado (rotacionado) a cada uso: todo `POST /auth/refresh` bem-sucedido invalida o token usado e emite um novo, mantendo uma cadeia (`replaced_by_id`) para detecção de reuso.
- **Detecção de reuso**: se um refresh token já rotacionado (que não deveria mais existir como "ativo") for apresentado novamente, isso indica que o token pode ter sido roubado e já usado por um atacante — o sistema revoga **toda a cadeia** de tokens daquele usuário/dispositivo e força novo login. Este é o motivo central de rotacionar em vez de reusar o mesmo refresh token por 30 dias inteiros.
- **Janela de graça contra falso positivo de corrida** (`refresh_token_reuse_grace_seconds`, padrão 5s, ADR-062): duas requisições quase simultâneas com o mesmo cookie (ex.: duas abas do navegador renovando ao mesmo tempo logo após o access token em memória expirar) apresentam o mesmo token já rotacionado por uma das duas — sem essa janela, isso era indistinguível de reuso malicioso e derrubava a sessão inteira mesmo sendo uso legítimo. Só uma reapresentação **fora** dessa janela (`replaced_by_id` setado há mais de alguns segundos, ou token revogado por logout explícito — sem `replaced_by_id`) ainda dispara a revogação total.
- Armazenado em cookie `HttpOnly; Secure (produção); SameSite=None (produção) / Strict (dev); Path=/api/v1/auth`. `HttpOnly` impede leitura via JavaScript (mitiga XSS); `Path` restrito reduz superfície de envio do cookie a apenas as rotas que precisam dele. Ver ADR-062 sobre por que `SameSite` difere entre ambientes.

## 3. Cookies HttpOnly e por que o Access Token NÃO fica em cookie

Decisão deliberada: o **access token** vive em memória no frontend (variável de módulo), não em cookie. Se estivesse em cookie (mesmo `HttpOnly`), toda requisição à API o enviaria automaticamente, tornando a aplicação vulnerável a CSRF em **todas** as rotas mutáveis, não apenas em `/auth/refresh`. Mantendo o access token fora de cookie, CSRF só precisa ser mitigado no único endpoint que de fato depende de cookie de autenticação (`/auth/refresh`) — superfície de proteção mínima necessária, não máxima por precaução genérica.

Trade-off aceito: em caso de XSS bem-sucedido, o atacante pode ler o access token em memória (mas não o refresh token, que é `HttpOnly`) — limita o dano à janela de 15 minutos do access token comprometido, não a 30 dias. **Reafirmado** na auditoria completa da Sprint 14.6 (ADR-032) — decisão arquitetural, não incremental; fechar exigiria redesenhar autenticação, não ajustar um parâmetro.

## 4. CSRF

Aplica-se apenas a `POST /auth/refresh` (única rota que depende de cookie para autenticar). Estratégia: **double-submit cookie** — um cookie adicional, não-`HttpOnly` (`csrf_token`), é emitido no login; o frontend lê esse valor e o envia em um header customizado (`X-CSRF-Token`) em toda chamada a `/auth/refresh`. O backend compara header e cookie; JavaScript malicioso em outra origem não consegue ler o cookie `csrf_token` do FlowDesk para replicar o header (same-origin policy), então uma requisição forjada por um site de terceiro falha essa checagem mesmo que o cookie de refresh seja enviado automaticamente pelo navegador.

**Pré-requisito de deploy (ADR-063):** o double-submit só funciona se o SPA conseguir ler `csrf_token` via `document.cookie` — ou seja, se o cookie for gravado no **mesmo domínio do SPA**. Com o SPA em `flowdesk.eduardoaholmer.dev` chamando a API direto em `onrender.com`, o cookie fica no domínio da API e é invisível ao JavaScript do SPA: `hasSessionCookie()` sempre falha e a sessão não sobrevive a um reload. Por isso o frontend de produção fala com a API pelo proxy da Vercel (`/api/*` → Render, `frontend/vercel.json`), com `VITE_API_URL=/api/v1`.

## 5. CORS

- Produção: origem permitida = domínio exato do frontend (lista explícita via `Settings`, nunca wildcard `*` combinado com `allow_credentials=True` — combinação proibida pela própria spec CORS por bom motivo).
- Desenvolvimento: origem `http://localhost:5173` (Vite) explicitamente configurada, não `*`, para que o comportamento de desenvolvimento espelhe produção e bugs de CORS sejam pegos cedo.
- Métodos permitidos: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`. `PUT` só entrou na Sprint 10.4: desde a Sprint 9.3 o preflight de `PUT .../permission-overrides` respondia 400 quando SPA e API estavam em origens diferentes (ADR-075). Teste de contrato cobre o preflight de cada método usado pela API.
- Origens que não cabem numa lista fixa (previews da Vercel do próprio projeto) entram por `CORS_ORIGIN_REGEX`, opcional e sem default (ADR-067). Nunca um `*.vercel.app` genérico: qualquer conta da Vercel cria subdomínios ali, e com `allow_credentials=True` isso tornaria confiável o site de qualquer pessoa.
- `allow_credentials=True` (necessário para o cookie de refresh trafegar cross-origin entre o domínio do frontend e da API). **Importante** (ADR-062): o deploy real (`DEPLOY.md`) coloca frontend e API em **sites diferentes** (domínio próprio na Vercel vs. subdomínio `onrender.com`), não apenas origens/subdomínios distintos do mesmo site — isso é o que exige `SameSite=None` nos cookies de auth em produção (ver §2); `SameSite=Strict`/`Lax` simplesmente nunca envia o cookie numa chamada cross-site, independente de CORS/`allow_credentials` estarem corretos. **Atualização (ADR-063)**: `SameSite=None` sozinho não bastava — o cookie `csrf_token` ficava no domínio da API e, por isso, invisível ao `document.cookie` do SPA (o double-submit do §4 falhava sempre), e navegadores que bloqueiam/particionam cookies de terceiros (Safari, Firefox, aba anônima do Chrome) nem enviavam o `refresh_token`. Em produção o SPA agora fala com a API **same-origin**, via rewrite da Vercel (`/api/*` → Render, `frontend/vercel.json`); CORS continua configurado para quem chamar a URL do Render diretamente.
- `allow_methods`/`allow_headers` (Sprint 8.7) também são listas explícitas, não `*` — `["GET", "POST", "PATCH", "DELETE", "OPTIONS"]` e `["Authorization", "Content-Type", "X-CSRF-Token"]`, os únicos método/headers que a API de fato usa (auditado contra todo `router.py` e `frontend/src/shared/lib/httpClient.ts`). `expose_headers=["X-Request-ID"]` permite que o frontend/devtools leia o header de correlação da resposta.

## 6. Rate Limiting

- Implementado via Redis (janela deslizante), no middleware (`docs/06-backend.md` §5), antes de qualquer lógica de negócio ser executada — uma requisição limitada nunca chega a tocar o banco.
- Limites diferenciados por sensibilidade de rota:
  - `/auth/login`, `/auth/register`: 5 requisições/minuto por IP (mitiga força bruta e enumeration de e-mail).
  - `/auth/password-reset/request`, `/auth/password-reset/confirm`: 5 requisições/minuto por IP (Sprint 9, ADR-017) — mesmo tier de login/register: `request` sem limite permitiria esgotar a tabela de tokens e sondar existência de e-mail por timing; `confirm` sem limite permitiria tentativas de adivinhar um token (mitigado principalmente pela entropia do token em si — 256 bits —, rate limit é defesa em profundidade).
  - `/auth/refresh`: 10 requisições/minuto pela identidade da sessão (hash do próprio cookie `refresh_token`), com IP como fallback se o cookie não vier. Não é "por usuário" na prática: a identidade do usuário só é conhecida após consultar o banco, o que contradiz checar o limite *antes* de qualquer acesso a dado (ver ADR-008).
  - `/auth/{google,github}/callback` e `/integrations/github/setup` (retorno da instalação do GitHub App, Sprint 10.1): 10 requisições/minuto por IP — as três rotas trocam um `code` com o provedor.
  - `POST /webhooks/github` (Sprint 10.2): 300 requisições/minuto por IP, em chave própria — sem ela, cairia no limite de 60/min das rotas sem Bearer, que uma rajada de eventos do GitHub estoura. É só um freio grosseiro: quem autentica é o HMAC (§18), e o IP visto hoje é o do proxy (ADR-067).
  - `POST /demo/sessions` (Sprint 11.2, ADR-078): 20 requisições/**hora** por IP, em chave própria — cada chamada cria um sandbox inteiro no banco, então o freio é por hora, não por minuto. Generoso porque o IP visto hoje é o do proxy (ADR-063/ADR-067) e visitantes diferentes podem cair na mesma chave; o limite que protege o banco de verdade é o teto global de sandboxes ativos (`DEMO_MAX_ACTIVE_SANDBOXES`, §8.8).
  - API em geral (autenticado, Bearer válido): 300 requisições/minuto por usuário — generoso o suficiente para uso normal intenso (múltiplas abas, polling), restritivo o suficiente para conter um cliente com bug em loop.
  - API em geral (sem Bearer válido — ausente, malformado ou expirado): 60 requisições/minuto por IP (Sprint 9, ADR-017) — antes desse tier existir, essa classe de requisição não era limitada de jeito nenhum (só a rejeição de `get_current_user` a barrava, sem custo de rate limit), deixando qualquer rota autenticada sondável/floodável sem token nenhum.
- Resposta `429` inclui header `Retry-After`.

## 7. Hash de senhas

Argon2id (vencedor da Password Hashing Competition, resistente tanto a ataque por GPU quanto por side-channel — motivo de preferi-lo a bcrypt, que é adequado mas mais antigo e com menos resistência a paralelização por hardware dedicado). Parâmetros de custo (memória/iterações/paralelismo) calibrados para ~250ms por hash no hardware de produção alvo, revisados a cada major version do projeto conforme guidance da OWASP evolui.

## 8. Validação de permissões (RBAC — Sprint 5)

Ver `CLAUDE.md` §10 e `docs/06-backend.md` §8 para a implementação (`core/permissions.py::Permission`, `core/authorization.py::ROLE_PERMISSIONS`/`PermissionService`).

### 8.1 Fluxo de autorização

Toda decisão de autorização passa pelo mesmo caminho, sem exceção — nenhuma rota ou service reimplementa `if member.role == ...`:

```
Request -> Authentication (get_current_user) -> Workspace Context (get_workspace_context)
        -> Permission Service (PermissionService.can/require) -> Service Layer -> Repository
```

- **Authentication** resolve `CurrentUser` a partir do Bearer JWT (Sprint 3, inalterado).
- **Workspace Context** (`core/authorization.py::get_workspace_context`) resolve `workspace_id` do path e confirma que o chamador é membro ativo daquele workspace — não-membro e workspace inexistente colapsam no mesmo `workspace_not_found` (404, §9.1).
- **Permission Service** (`PermissionService.can`/`.require`) consulta a permissão exigida contra o papel do membro resolvido. Rotas declaram isso via `Depends(require_permission(Permission.X))` — nunca um `if` manual no corpo da rota (`CLAUDE.md` §10).
- Só depois de passar por essas três etapas o **Service Layer** é chamado — que já pode assumir a chamada autorizada, e só volta ao `PermissionService` para checagens contextuais que dependem de um recurso já buscado (ex.: `require_can_manage_member`, §8.4).

### 8.2 Catálogo de permissões

Permissões são strings estáveis `"<domínio>.<ação>"` (`core/permissions.py::Permission`), nunca literais soltos:

| Domínio | Permissões |
|---|---|
| Workspace | `workspace.view`, `workspace.update`, `workspace.delete`, `workspace.invite`, `workspace.transfer_ownership`, `workspace.manage_permissions`, `workspace.manage_integrations` *(Sprint 10.1, ADR-068)* |
| Membros | `member.remove`, `member.update_role` |
| Projetos | `project.create`, `project.read`, `project.update`, `project.delete` |
| Issues *(feature na Sprint 7)* | `issue.create`, `issue.read`, `issue.update`, `issue.delete`, `issue.assign`, `issue.change_status` |
| Comentários *(feature na Sprint 8)* | `comment.create`, `comment.update`, `comment.delete` |
| Labels *(feature na Sprint 8)* | `label.create`, `label.read`, `label.update`, `label.delete` |
| Anexos *(feature na Sprint 8)* | `attachment.create`, `attachment.delete` |
| Status de Issue *(feature na Sprint 9.2, ADR-056)* | `workflow_state.read`, `workflow_state.manage` |

Todas as permissões acima, exceto as três marcadas `LOCKED_PERMISSIONS` (`workspace.delete`, `workspace.transfer_ownership`, `workspace.manage_permissions`), podem ser individualmente concedidas/revogadas por workspace para `ADMIN`/`MEMBER`/`GUEST` via `PermissionOverride` (Sprint 9.3, ADR-058) — ver §8.7.

A feature de Projetos (Sprint 6), a de Issues (Sprint 7) e as de Comentários/Labels/Anexos (Sprint 8, `docs/08-roadmap.md`) foram implementadas sem nenhuma mudança de desenho de RBAC: `core/permissions.py` e `core/authorization.py::ROLE_PERMISSIONS` já traziam todas as permissões acima, corretamente posicionadas na matriz, desde que foram modeladas preventivamente na Sprint 5 (ADR-010). Cada feature só passou a exercitá-las via `Depends(require_permission(...))` — Issues foi a primeira a exercitar de fato o `OWNERSHIP_OVERRIDE_PERMISSIONS` (§8.5) em produção, para `issue.delete`; Comentários e Anexos (Sprint 8) seguem o mesmo padrão para `comment.update`/`comment.delete`/`attachment.delete`.

### 8.3 Matriz de permissões por papel

A fonte de verdade é `ROLE_PERMISSIONS`/`OWNERSHIP_OVERRIDE_PERMISSIONS` em `core/authorization.py` — esta tabela é a descrição legível para humanos; divergência entre as duas é bug. Esta é a matriz **padrão**: um workspace pode desviar dela por `PermissionOverride` (Sprint 9.3, §8.7) — a tabela abaixo continua sendo o comportamento de todo workspace sem override configurado.

| Permissão | OWNER | ADMIN | MEMBER | GUEST | Observação |
|---|---|---|---|---|---|
| `workspace.view` | ✅ | ✅ | ✅ | ✅ | Requisito mínimo para qualquer ação — sem ela, o service nem resolve o `WorkspaceContext`. |
| `workspace.update` | ✅ | ✅ | ❌ | ❌ | |
| `workspace.delete` | ✅ | ❌ | ❌ | ❌ | Única ação irreversível do domínio — reservada ao dono, nunca delegável a ADMIN. |
| `workspace.invite` | ✅ | ✅ | ❌ | ❌ | Cobre criar, listar e cancelar convite — mesma checagem para as três ações (eram idênticas antes da Sprint 5 via `_require_role`, ADR-009). |
| `workspace.transfer_ownership` | ✅ | ❌ | ❌ | ❌ | Segunda ação irreversível/de posse do domínio, junto de `workspace.delete` — nem ADMIN pode transferir a propriedade de outro OWNER. Única forma de qualquer membro virar OWNER fora da criação do workspace (Sprint 17.1/M6, ADR-036/037). |
| `workspace.manage_permissions` | ✅ | ❌ | ❌ | ❌ | Terceira permissão `LOCKED_PERMISSIONS` (Sprint 9.3/ADR-058) — gerencia os overrides de §8.7. Nem ADMIN a tem, mesmo já gerenciando membros/status: evita auto-escalonamento via toggle. |
| `workspace.manage_integrations` | ✅ | ✅ | ❌ | ❌ | Conectar, listar e desconectar contas do GitHub (Sprint 10.1, ADR-068). Não é `LOCKED`: pode ser concedida ou revogada por override. A permissão é conferida de novo no retorno do GitHub (§17). |
| `member.remove` | ✅ | ✅ (exceto OWNER) | ❌ | ❌ | Exceção "exceto OWNER" é contextual (`require_can_manage_member`, §8.4), não expressável na matriz estática. |
| `member.update_role` | ✅ | ✅ (exceto OWNER) | ❌ | ❌ | Idem. Promover alguém a OWNER é sempre rejeitado (422 na validação de schema) — a única forma de promoção a OWNER é `workspace.transfer_ownership`, acima. |
| `project.create` / `update` / `delete` | ✅ | ✅ | ❌ | ❌ | |
| `project.read` | ✅ | ✅ | ✅ | ✅ | |
| `issue.create` | ✅ | ✅ | ✅ | ❌ | |
| `issue.read` | ✅ | ✅ | ✅ | ✅ | |
| `issue.update` | ✅ | ✅ | ✅ | ❌ | MEMBER edita qualquer issue do workspace, não só a própria (Issue não é escopada por time desde a Sprint 7 — ADR-012). |
| `issue.delete` | ✅ | ✅ | ✅ (só a própria) | ❌ | MEMBER só via **ownership override** (§8.5) — não está no conjunto base do papel. |
| `issue.assign` / `issue.change_status` | ✅ | ✅ | ✅ | ❌ | |
| `comment.create` | ✅ | ✅ | ✅ | ✅ | GUEST é o único caso "somente leitura + comentário" — pensado para stakeholders externos (`docs/00-product-vision.md` §5). |
| `comment.update` / `comment.delete` | ✅ | ✅ | ✅ (só o próprio) | ✅ (só o próprio) | MEMBER/GUEST só via ownership override. |
| `label.create` | ✅ | ✅ | ✅ | ❌ | |
| `label.read` | ✅ | ✅ | ✅ | ✅ | |
| `label.update` / `label.delete` | ✅ | ✅ | ❌ | ❌ | Sem ownership override — quem cria uma label não ganha direito extra de editá-la/excluí-la (ADR-013). |
| `attachment.create` | ✅ | ✅ | ✅ | ✅ | Mesmo papel de `comment.create` — qualquer membro (incl. GUEST) pode anexar arquivo a uma issue que já pode ler. |
| `attachment.delete` | ✅ | ✅ | ✅ (só o próprio) | ✅ (só o próprio) | MEMBER/GUEST só via **ownership override** (§8.5) — quem enviou o anexo pode removê-lo. |
| `workflow_state.read` | ✅ | ✅ | ✅ | ✅ | Qualquer membro precisa ver os status para renderizar o board/badges de issue. |
| `workflow_state.manage` | ✅ | ✅ | ❌ | ❌ | Cobre criar, editar, reordenar e excluir status — configuração de workspace, mesmo nível de `label.update`/`delete`. Sem ownership override. |

### 8.4 Regra contextual: gerenciamento de membro

`member.remove`/`member.update_role` concedem a permissão *base* a OWNER/ADMIN (checado por `Depends(require_permission(...))`, antes do service ser chamado), mas "ADMIN não pode gerenciar um OWNER" só é decidível depois que o service busca a `WorkspaceMember`-alvo pelo `member_id` do path — o papel do alvo não está disponível na etapa de Workspace Context. Por isso o service chama `PermissionService.require_can_manage_member(actor_role, target_role)` explicitamente, gerando `403 cannot_manage_owner` quando um ADMIN mira um OWNER. Adicionalmente, gerenciar a própria associação por esses endpoints (`member_id` = o próprio chamador) é sempre rejeitado com `409 cannot_manage_own_membership` — sair é `DELETE .../members/me`, trocar o próprio papel é `POST .../members/{member_id}/transfer-ownership` (Sprint 17.1/M6, `workspace.transfer_ownership`, §8.2/8.3), que rejeita alvo = o próprio chamador com `409 cannot_transfer_ownership_to_self`.

### 8.5 Ownership override

Além da matriz por papel, `OWNERSHIP_OVERRIDE_PERMISSIONS` (`comment.update`, `comment.delete`, `issue.delete`, `attachment.delete`) concede a permissão a **qualquer** papel quando o chamador é o dono do recurso (`resource_owner_id == member.user_id`), independente do que a matriz base do papel diz. Isso modela "excluir issue/comentário/anexo próprio" sem uma segunda matriz por recurso: o papel decide o caso geral, a posse decide a exceção. `PermissionService.can(member=..., permission=..., resource_owner_id=...)` é o único lugar que resolve essa combinação. `label.update`/`label.delete` deliberadamente **não** entram nesse conjunto (§8.3) — Label é tratado como recurso compartilhado do workspace, não pessoal de quem a criou (ADR-013).

### 8.6 Auditoria de acesso negado

Toda chamada a `PermissionService.require`/`.require_can_manage_member` que resulta em negação emite um log estruturado (`structlog`, `CLAUDE.md` §9) no nível `WARNING` com `event="permission_denied"`, `user_id`, `workspace_id`, `role` e `permission` — nunca persistido em `workspace_activity_logs` (reservada a eventos de negócio bem-sucedidos, ADR-009 Decisão 1), mas suficiente para detecção de abuso via agregação de logs.

`GUEST` é um papel somente leitura + comentário, pensado para stakeholders externos observando o progresso sem poder alterar o trabalho — fora do MVP (ver `docs/00-product-vision.md` §5), mas já modelado na matriz para não exigir migração de schema quando for implementado.

### 8.7 Overrides de permissão por workspace (Sprint 9.3, ADR-058)

Meio-termo entre o RBAC fixo original e cargos totalmente arbitrários (decisão registrada na ADR-056): permissões são individualmente ligáveis/desligáveis **dentro** dos 4 papéis fixos, não uma tabela de cargos nova. `PermissionOverride` (`workspace_id`, `role`, `permission`, `granted`) guarda só os desvios — ausência de linha é sempre "segue `ROLE_PERMISSIONS`". `OWNER` nunca é customizável (sempre `frozenset(Permission)` inteiro) e as três `LOCKED_PERMISSIONS` (`workspace.delete`, `workspace.transfer_ownership`, `workspace.manage_permissions`) nunca podem ser concedidas a outro papel, mesmo via override — validado em `PermissionOverrideService.set_override`, não só na UI.

`PermissionService.can()` resolve a decisão final em ordem: **(1)** se a permissão foi explicitamente revogada para o papel do chamador naquele workspace → nega, mesmo que a matriz base ou o ownership override (§8.5) concederiam; **(2)** senão, se foi explicitamente concedida (override) ou já está na matriz base → concede; **(3)** senão, cai no ownership override de §8.5 como já fazia antes desta sprint. O ponto (1) é deliberado: revogar `comment.delete` para `MEMBER` remove a ação por completo, inclusive sobre o próprio comentário — um workspace que desliga uma permissão espera que ela suma de verdade, não que sobreviva por uma exceção lateral.

Os overrides do papel do chamador são resolvidos uma vez por requisição em `get_workspace_context` (junto com `Workspace`/`WorkspaceMember`) e passados a `require_permission`/`PermissionService` como dois `frozenset[Permission]` (`granted_overrides`/`revoked_overrides`) — nenhum dos 44+ call sites de `Depends(require_permission(...))` espalhados pelas rotas precisou mudar; o mecanismo inteiro vive em `core/authorization.py` + `features/permissions/`.

Gerenciar os overrides (`GET`/`PUT .../permission-overrides`, `docs/04-api-design.md` §5.2) exige `workspace.manage_permissions`, que só `OWNER` tem — nem `ADMIN` gerencia a própria régua de permissões, mesmo já gerenciando membros e status do board, para não abrir caminho de auto-escalonamento.

### 8.8 Sandbox da demo pública (Sprint 11.1, ADR-078)

Antes do passo (1) de §8.7, `PermissionService.can()` confere se o workspace é um sandbox da demo (`Workspace.is_demo`, resolvido junto em `get_workspace_context`). Se for, `DEMO_RESTRICTED_PERMISSIONS` são negadas para qualquer papel, inclusive `OWNER`, e nenhum override as concede:

| Permissão | Por que o sandbox não executa |
|---|---|
| `workspace.invite` | uma pessoa real entraria num workspace que será apagado |
| `workspace.manage_integrations` | uma instalação real do GitHub App ficaria presa a um workspace efêmero |
| `workspace.delete` | beco sem saída: a conta demo não cria outro workspace |
| `attachment.create` | a limpeza apaga linhas, não arquivos, e o upload viraria hospedagem de arquivo de terceiros |

`require` levanta `DemoActionNotAllowedError` (403, `demo_action_not_allowed`), subclasse de `PermissionDeniedError` com `code` próprio. O sinal é o workspace, não o usuário: a restrição protege o sandbox, seja quem for o membro. A rechecagem de `workspace.manage_integrations` no retorno do GitHub (`GitHubIntegrationService`) passa o mesmo sinal.

Duas ações não têm workspace no path: criar workspace e aceitar convite. Elas usam a dependency `require_full_account` (`core/authorization.py`), que recusa conta demo (`CurrentUser.is_demo`) com o mesmo erro. Sem ela, a conta demo criaria um workspace que não é sandbox (escaparia da limpeza e das restrições) ou entraria num workspace real, e a limpeza do usuário quebraria por FK.

**Criação e vida do sandbox (Sprint 11.2).** `POST /demo/sessions` é público, então tem três freios: rate limit de 20/hora por IP (§6), teto global de sandboxes ativos (`DEMO_MAX_ACTIVE_SANDBOXES`, padrão 200; `0` desliga a demo; acima dele, `429 demo_capacity_reached`) e expiração fixa de 24h, conferida no access token (`get_current_user`) e no refresh (`AuthService.refresh`). A conta do visitante não tem senha (`password_hash NULL`), os e-mails do sandbox usam o domínio reservado `.invalid` (nenhum e-mail sai) e `POST /auth/password-reset/request` ignora conta demo. Cada criação apaga antes até 20 sandboxes expirados (`DemoRepository.purge`, `SELECT ... FOR UPDATE SKIP LOCKED` para criações simultâneas não disputarem o mesmo lote); a lista de tabelas da purga é explícita e um teste falha se uma tabela nova que aponte para workspaces ou usuários ficar de fora.

## 9. Isolamento entre Workspaces (multi-tenancy)

Defesa em profundidade, duas camadas independentes que precisam **ambas** falhar para haver vazamento cross-tenant:

1. **Camada de autorização**: todo método de service que opera sobre um `workspace_id` resolve a `WorkspaceMember` do chamador para aquele workspace antes de prosseguir — se não existir (workspace inexistente **ou** existente mas o chamador não é membro), levanta `WorkspaceNotFoundError` (404). Ações que exigem um papel específico (`OWNER`/`ADMIN`) fazem uma segunda checagem, `PermissionDeniedError` (403), só depois de confirmar que o chamador é membro.
2. **Camada de dados**: todo repository recebe `workspace_id` explicitamente e o aplica no `WHERE` de toda query (`CLAUDE.md` §6, `docs/03-database.md` §4) — mesmo que a camada de autorização tivesse um bug, uma query mal-intencionada para o `workspace_id` errado simplesmente não encontraria linhas (retorna 404, nunca dado de outro tenant).

Um único ponto de falha (ex.: esquecer de checar autorização em uma rota nova) não é suficiente para vazar dado entre tenants — é preciso que o desenvolvedor também esqueça de aplicar o filtro de `workspace_id` no repository, o que é estruturalmente difícil de esquecer porque o parâmetro é obrigatório na assinatura do método (não opcional com default `None`).

**Implementado desde a Sprint 5** exatamente como descrito acima: a checagem de posse (`get_workspace_context`) e de papel (`Depends(require_permission(Permission.X))`) vivem em `core/authorization.py`, resolvidas antes do service layer ser chamado — nenhuma rota ou service reimplementa a checagem (`CLAUDE.md` §10). Isso substitui as duas funções puras que a Sprint 4 usava como ponto de substituição único (`_require_member`/`_require_role`, `backend/src/features/workspaces/service.py`, removidas nesta sprint) sem alterar a garantia de isolamento em si (item 1 acima), só centralizá-la e dar a ela granularidade ação-por-ação via `PERMISSION_MATRIX`. Ver ADR-009 (Sprint 4) e ADR-010 (Sprint 5) em `docs/09-decision-log.md`.

### 9.1 Não-membro nunca recebe 403

Uma rota `/workspaces/{workspace_id}/...` chamada por alguém que não é membro daquele workspace responde **404**, nunca 403 — mesmo quando o workspace existe. Confirmar com 403 revelaria a um atacante que um dado `workspace_id` é válido (enumeration), o mesmo racional já aplicado a `invalid_credentials` (§10) e a qualquer lookup por ID de outro tenant. `403` só aparece quando o chamador **é** membro confirmado, mas com papel insuficiente para a ação (ex.: `MEMBER` tentando `PATCH` um workspace, ação restrita a `OWNER`).

## 10. Proteção contra acesso indevido — checklist consolidado

- IDs nunca são sequenciais/adivinháveis (UUID v7, `docs/03-database.md` §1) — mas isso é defesa superficial; a defesa real é a checagem de posse em toda leitura por ID (um UUID de outro workspace corretamente retorna `404`, não `403`, para não confirmar a existência do recurso a quem não tem acesso).
- Mensagens de erro de autenticação são deliberadamente genéricas (`invalid_credentials` tanto para e-mail inexistente quanto senha errada) — evita enumeration de e-mails cadastrados. Isso por si só não basta: sem cuidado extra, a resposta para "e-mail inexistente" seria muito mais rápida que "senha errada" (que roda Argon2id), vazando a mesma informação por tempo de resposta. Mitigação: quando o e-mail não existe, o login ainda roda uma verificação Argon2id contra um hash dummy fixo antes de retornar o erro, igualando o tempo dos dois caminhos (ADR-008).
- Toda ação destrutiva de alto impacto (excluir workspace, remover membro `OWNER`... este último é bloqueado por regra, não apenas por confirmação de UI) tem checagem server-side independente da confirmação de UI (RNF-UX-02 é UX, não segurança — a garantia real é sempre no backend).
- Segredos (chave privada JWT, credenciais de banco/Redis) nunca em código-fonte ou committed — apenas em variáveis de ambiente/secret manager do ambiente de deploy (`docs/06-backend.md` §10).
- Upload de anexo (Sprint 8) valida `Content-Type` contra uma lista branca (`Settings.allowed_upload_content_types`) — nunca a extensão do arquivo, trivialmente forjável — e um teto de tamanho (`Settings.max_upload_size_bytes`, 10 MB por padrão), ambos antes de persistir qualquer byte em disco. `storage_key` é um nome gerado (prefixado por UUID), nunca o nome original do arquivo, evitando colisão e path traversal via nome de arquivo malicioso (`core/storage.py::LocalStorageProvider`).

## 11. Diagramas de fluxo (Sprint 3)

### Login

```mermaid
sequenceDiagram
    participant C as Cliente
    participant A as API (AuthService)
    participant DB as PostgreSQL

    C->>A: POST /auth/login { email, password }
    A->>DB: SELECT user WHERE lower(email) = ?
    alt usuário não existe
        A->>A: perform_dummy_verification (iguala tempo de resposta)
        A-->>C: 401 invalid_credentials
    else usuário existe
        A->>A: verify_password (Argon2id)
        alt senha incorreta
            A-->>C: 401 invalid_credentials
        else senha correta
            A->>DB: INSERT Session
            A->>DB: INSERT RefreshToken (hash SHA-256)
            A->>A: create_access_token (RS256, 15 min)
            A-->>C: 200 { access_token, user } + Set-Cookie refresh_token (HttpOnly) + csrf_token
        end
    end
```

### Refresh (com rotação e detecção de reuso)

```mermaid
sequenceDiagram
    participant C as Cliente
    participant A as API (AuthService)
    participant DB as PostgreSQL

    C->>A: POST /auth/refresh (cookie refresh_token + header X-CSRF-Token)
    A->>A: compara X-CSRF-Token com cookie csrf_token
    alt CSRF não bate
        A-->>C: 401 invalid_refresh_token
    else CSRF ok
        A->>DB: SELECT RefreshToken WHERE token_hash = sha256(cookie)
        alt token não encontrado ou expirado
            A-->>C: 401 invalid_refresh_token
        else token já revogado (reuso)
            A->>DB: UPDATE Session + RefreshToken SET revoked_at (toda a sessão)
            A-->>C: 401 invalid_refresh_token
        else token ativo
            A->>DB: INSERT novo RefreshToken
            A->>DB: UPDATE token antigo SET revoked_at, replaced_by_id
            A->>A: create_access_token (novo)
            A-->>C: 200 { access_token } + Set-Cookie refresh_token (rotacionado)
        end
    end
```

### Ciclo de vida de Session/RefreshToken

```mermaid
stateDiagram-v2
    [*] --> Ativo: login (cria Session + RefreshToken)
    Ativo --> Rotacionado: POST /auth/refresh bem-sucedido
    Rotacionado --> [*]: token antigo, nunca mais aceito
    Ativo --> Revogado: POST /auth/logout
    Ativo --> Revogado: POST /auth/logout-all
    Rotacionado --> RevogacaoDeDefesa: token antigo reapresentado (reuso detectado)
    RevogacaoDeDefesa --> Revogado: toda a Session e seus RefreshTokens
    Revogado --> [*]
```

`Session` é o nível que efetivamente controla acesso (`docs/09-decision-log.md` ADR-007, Decisão 3): revogar uma `Session` revoga em cascata todo `RefreshToken` ainda ativo dela, e é o mesmo mecanismo usado tanto por `logout` (uma sessão) quanto por `logout-all` (todas as sessões do usuário) quanto pela detecção de reuso (defesa automática).

## 12. Diagramas de fluxo (Sprint 4)

### Convite: criação → aceite

```mermaid
sequenceDiagram
    participant O as OWNER/ADMIN
    participant A as API (InvitationService)
    participant DB as PostgreSQL
    participant I as Convidado

    O->>A: POST /workspaces/{id}/invitations { email, role }
    A->>DB: SELECT WorkspaceMember do chamador
    alt chamador não é membro
        A-->>O: 404 workspace_not_found
    else papel insuficiente (não OWNER/ADMIN)
        A-->>O: 403 permission_denied
    else autorizado
        A->>DB: já é membro? já existe convite pendente?
        alt e-mail já é membro ativo
            A-->>O: 409 already_member
        else convite pendente já existe
            A-->>O: 409 invitation_already_pending
        else pode convidar
            A->>A: gera token opaco (32 bytes), guarda só o hash (SHA-256)
            A->>DB: INSERT Invitation (expires_at = agora + 7 dias)
            A->>DB: INSERT WorkspaceActivityLog (invitation.sent)
            A-->>O: 201 { invitation, token }  note: token em texto plano só aqui
        end
    end

    O-->>I: repassa o token (fora da API — sem envio de e-mail nesta sprint)
    I->>A: POST /invitations/{token}/accept (autenticado)
    A->>DB: SELECT Invitation WHERE token_hash = sha256(token)
    alt token não encontrado
        A-->>I: 404 invitation_not_found
    else expirado ou já aceito
        A-->>I: 409 invitation_expired
    else e-mail do convite ≠ e-mail do autenticado
        A-->>I: 403 invitation_email_mismatch
    else já é membro
        A-->>I: 409 already_member
    else válido
        A->>DB: INSERT WorkspaceMember (role do convite)
        A->>DB: UPDATE Invitation SET accepted_at
        A->>DB: INSERT WorkspaceActivityLog (invitation.accepted)
        A-->>I: 200 { workspace_member }
    end
```

### Contexto Multi-Tenant — resolução de acesso por requisição

Não existe "workspace ativo" guardado em sessão de servidor — cada requisição a um recurso de tenant carrega `workspace_id` explícito no path (`CLAUDE.md` §4), e o service resolve posse a cada chamada, sem cache entre requisições (`core/security.py::CurrentUser` nunca embute papel/workspace — mesmo racional do JWT em `docs/06-backend.md` §7, evita permissão "stale"). "Alternar workspace" no frontend é só trocar qual `workspace_id` compõe a próxima URL chamada; ver ADR-009 para a justificativa completa de não introduzir um endpoint/estado de "workspace ativo".

```mermaid
flowchart TD
    Req["Requisição autenticada\nBearer + workspace_id no path"] --> Ctx["get_workspace_context\n(core/authorization.py)"]
    Ctx -->|"não é membro (ou workspace não existe)"| NF["404 workspace_not_found"]
    Ctx -->|"é membro"| Perm["Depends(require_permission(Permission.X))\nPermissionService.can(member, permission)"]
    Perm -->|"permissão negada"| PD["403 permission_denied\n(log WARNING permission_denied)"]
    Perm -->|"permissão concedida"| Svc["Service Layer\n(regra de negócio)"]
    Svc --> Repo["Repository: WHERE workspace_id = :id"]
    Repo --> DB[(PostgreSQL\nfiltrado por workspace_id)]
```

Ver §13 abaixo (Sprint 5) para o detalhamento completo do fluxo de autorização, incluindo a checagem contextual de gerenciamento de membro.

## 13. Diagramas de fluxo (Sprint 5 — RBAC)

### Autorização de uma rota protegida (ex.: `PATCH /workspaces/{workspace_id}`)

```mermaid
sequenceDiagram
    participant C as Cliente
    participant Auth as get_current_user
    participant Ctx as get_workspace_context
    participant Perm as PermissionService
    participant Svc as WorkspaceService
    participant DB as PostgreSQL

    C->>Auth: Bearer <access_token>
    Auth-->>Ctx: CurrentUser
    Ctx->>DB: SELECT Workspace WHERE id = :workspace_id
    alt workspace não existe
        Ctx-->>C: 404 workspace_not_found
    else workspace existe
        Ctx->>DB: SELECT WorkspaceMember WHERE workspace_id + user_id
        alt chamador não é membro
            Ctx-->>C: 404 workspace_not_found
        else chamador é membro
            Ctx-->>Perm: WorkspaceContext(workspace, member)
            Perm->>Perm: can(member, Permission.WORKSPACE_UPDATE)
            alt permissão negada
                Perm->>Perm: log WARNING permission_denied
                Perm-->>C: 403 permission_denied
            else permissão concedida
                Perm-->>Svc: member (repassado pelo router se necessário)
                Svc->>DB: UPDATE Workspace ...
                Svc-->>C: 200 { data: workspace }
            end
        end
    end
```

### Gerenciar membro (`PATCH`/`DELETE .../members/{member_id}`) — checagem em duas etapas

```mermaid
flowchart TD
    Req["PATCH .../members/{member_id}\n{ role }"] --> Dep["Depends(require_permission(MEMBER_UPDATE_ROLE))\n(base: OWNER/ADMIN)"]
    Dep -->|"negado"| PD1["403 permission_denied"]
    Dep -->|"concedido"| Svc["WorkspaceService.update_member_role"]
    Svc --> Fetch["repo.get_member_by_id(workspace_id, member_id)"]
    Fetch -->|"não encontrado"| NF["404 member_not_found"]
    Fetch -->|"encontrado"| Self{"target.user_id == current_user.id?"}
    Self -->|"sim"| Own["409 cannot_manage_own_membership"]
    Self -->|"não"| Ctx["PermissionService.require_can_manage_member(\n  actor_role, target.role)"]
    Ctx -->|"ADMIN mirando OWNER"| PD2["403 cannot_manage_owner"]
    Ctx -->|"permitido"| Update["UPDATE role + activity_log member.role_changed"]
```

A mesma checagem em duas etapas (permissão base via `Depends`, regra contextual via `PermissionService` chamado explicitamente pelo service) se aplica a `member.remove` — só troca a ação final por `remove_member` + `activity_log member.removed`. Promover alguém a `OWNER` por este endpoint nunca chega a essa checagem: `MemberUpdateRoleRequest` rejeita `role: "OWNER"` na validação de schema (`422`, mesmo padrão de `InvitationCreateRequest`).

## 14. Security Headers (Sprint 8.7)

`SecurityHeadersMiddleware` (`docs/06-backend.md` §5) aplica os seguintes headers em toda resposta:

| Header | Valor | Racional |
|---|---|---|
| `X-Content-Type-Options` | `nosniff` | Impede que o navegador tente adivinhar o `Content-Type` de uma resposta (ex.: interpretar um upload como HTML/script). |
| `X-Frame-Options` | `DENY` | A API/SPA nunca deveria ser embutida em `<iframe>` de outra origem — mitiga clickjacking. |
| `Referrer-Policy` | `strict-origin-when-cross-origin` | Não vaza path/query da API em requisições de referrer cross-origin. |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=()` | Nenhuma feature de produto usa essas APIs de browser — desabilitadas explicitamente em vez de deixar o default do navegador. |
| `Strict-Transport-Security` | `max-age=63072000; includeSubDomains` | **Só em produção** (`ENVIRONMENT=production`) — sob HTTP puro de desenvolvimento local, o header não tem efeito protetivo e sinalizaria uma garantia que o ambiente não cumpre. |

Nenhum destes é configurável por variável de ambiente — são invariantes de segurança, não parâmetro de produto (`CLAUDE.md` §1.6).

## 15. Recuperação de senha (Sprint 9, RF-AUTH-06)

`POST /auth/password-reset/request` → `POST /auth/password-reset/confirm` (ADR-017 em `docs/09-decision-log.md` para o racional completo):

- **Anti-enumeration por padrão, não por exceção** (mesmo princípio do §10): `request` sempre responde `202`, exista ou não o e-mail informado — o único jeito de um chamador diferenciar os dois casos seria observar se um e-mail chegou, o que a API nunca confirma.
- **Token nunca trafega pela resposta HTTP** — diferente do token de convite de workspace (`docs/09-decision-log.md` ADR-009), que é devolvido em texto puro porque quem chama já é o dono legítimo da ação. Aqui o chamador de `request` é não-autenticado por definição (é o próprio mecanismo de recuperar acesso), então devolver o token seria um account takeover trivial para qualquer e-mail conhecido/adivinhado. A entrega é responsabilidade de `core/mail.py::MailSender` — `LoggingMailSender` (default, placeholder de desenvolvimento) loga só um preview truncado do token, nunca o valor completo (`CLAUDE.md` §9); `SMTPMailSender` (`MAIL_PROVIDER=smtp`, Sprint 17.3/M6, ADR-039) envia o token completo por e-mail real ao dono do endereço — não é uma violação do mesmo princípio, já que o destinatário do e-mail é justamente quem tem posse legítima daquele endereço, o mesmo dado que `request` já usou para decidir enviar. O log de `SMTPMailSender` nunca inclui o token nem a senha SMTP, só o e-mail de destino.
- **Token opaco de 256 bits, hash SHA-256 em repouso** — mesmo padrão de `RefreshToken`/`Invitation` (`token_hash` único, nunca o valor em texto puro persistido).
- **Uso único, vida curta**: `used_at` marcado na confirmação (não uma cadeia de rotação — não há "próximo" token aqui); expira em `PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` (default 30 min, bem menor que o refresh token de 30 dias ou o convite de 7 dias — a janela de exposição de um token que dá controle total da conta deve ser a menor praticável). Solicitar um novo token invalida qualquer token ativo anterior do mesmo usuário.
- **Confirmar reset revoga todas as sessões ativas** — mesmo efeito de `POST /auth/logout-all`: uma senha comprometida o bastante para justificar reset também compromete qualquer sessão já aberta com a senha antiga. Isso invalida refresh tokens; um access token JWT já emitido continua válido até sua expiração natural (15 min) — não há blocklist de `jti` ainda (ADR-005/008, melhoria futura não bloqueante).
- **Rate limit dedicado**: ambos os endpoints no mesmo tier de `login`/`register` (5/min por IP, §6).

## 16. Login social — Google/GitHub (ADR-061)

`GET /auth/{provider}/login` → `GET /auth/{provider}/callback` (Authorization Code flow, `docs/09-decision-log.md` ADR-061 para o racional completo).

- **Client secret nunca sai do backend**: o navegador é redirecionado direto para o provedor; o `code` de volta é trocado por um token e pelo perfil do usuário via chamada servidor-a-servidor (`GoogleOAuthClient`/`GitHubOAuthClient`, `httpx`). O frontend nunca recebe nem `client_id` nem `client_secret` — os botões de login social apenas navegam (`window.location.href`) para `GET /auth/{provider}/login`.
- **Proteção contra CSRF do handshake OAuth em si (`state`)**: um valor aleatório de 256 bits é gerado em `GET /auth/{provider}/login` e guardado em cookie próprio `oauth_state` (`HttpOnly`, 10 min de vida) — distinto do cookie `csrf_token` do resto do sistema, semânticas diferentes. `GET /auth/{provider}/callback` exige que o `state` da query bata (`secrets.compare_digest`) com o valor do cookie antes de prosseguir; qualquer divergência (ausência, cookie expirado, valor diferente) é tratada como possível ataque e recusada com o mesmo `code` genérico (`oauth_authentication_failed`).
- **`SameSite=Lax`, sempre, independente de ambiente, só para este cookie**: `oauth_state` precisa sobreviver à navegação de nível superior de volta ao domínio do FlowDesk vinda de `accounts.google.com`/`github.com` — um cookie `Strict` seria descartado pelo navegador nesse retorno cross-site, quebrando a checagem acima. O resto dos cookies deste sistema (`refresh_token`, `csrf_token`, `remember_me`) é `Strict` em dev e `None` em produção (ADR-062, §2) — nunca `Lax`.
- **Nenhuma credencial de provedor chega a log ou resposta HTTP**: `GoogleOAuthClient`/`GitHubOAuthClient` fazem a troca de `code`/token inteiramente em memória, dentro da mesma requisição; falha em qualquer etapa (rede, resposta malformada, campo obrigatório ausente no perfil) vira `OAuthProviderError` (`oauth_authentication_failed`) sem incluir o corpo da resposta do provedor no log.
- **Vínculo automático por e-mail só a contas sem senha (ADR-066)**: o cadastro por senha (`POST /auth/register`) não verifica o e-mail, então uma conta com senha pode ter sido criada por alguém que não é dono daquele e-mail (pre-account takeover: o atacante cadastra `vitima@...` com senha própria e espera a vítima entrar com Google). Login social com o e-mail de uma conta que tem senha é recusado com `oauth_email_already_registered` — a pessoa entra com e-mail e senha. Contas sem senha (criadas por outro provedor) continuam sendo vinculadas automaticamente.
- **E-mail precisa ser verificado pelo provedor para autorizar vínculo automático a uma conta existente**: Google precisa devolver `email_verified: true` no userinfo (checado em `GoogleOAuthClient`, nunca presumido); GitHub, quando `/user` omite o e-mail (marcado privado), exige buscar o primário **verificado** em `/user/emails` (nunca um e-mail não verificado) antes de vincular a uma conta já existente por esse e-mail — evita que alguém reivindique a conta de outra pessoa cadastrando um e-mail alheio não confirmado num provedor social.
- **Conta 100% social não tem senha**: `users.password_hash` é `NULL`able desde esta feature; `POST /auth/login` recusa uma conta assim com o mesmo `code` (`invalid_credentials`) de e-mail inexistente/senha errada — não revela que a conta existe mas não pode logar por senha (mesmo racional anti-enumeration do §10).
- **Erros do handshake nunca viram um JSON cru numa aba do navegador**: diferente de toda outra rota do sistema, `GET /auth/{provider}/login`/`callback` capturam a exceção de domínio localmente e traduzem para um `302` de volta à SPA (`{FRONTEND_BASE_URL}/oauth/callback?error=<code>`) — são as únicas rotas do sistema que fogem da regra "exceção de domínio sobe para o exception handler global" (`CLAUDE.md` §7), justificado por serem alvo de navegação de página inteira, não de `fetch`/`axios`.
- **Rate limit dedicado**: `GET /auth/{provider}/login` no mesmo tier de `login`/`register` (5/min por IP); `GET /auth/{provider}/callback` no mesmo tier de `refresh` (10/min por IP) — evita que alguém metralhe a troca de `code` por token adivinhando/reusando valores.
- **Cada provedor é opt-in por ambiente**: um provedor sem `client_id`/`client_secret`/`redirect_uri` configurados (`core/config.py`) responde `oauth_provider_not_configured` em vez de tentar chamá-lo sem credenciais — o botão correspondente continua visível no frontend (sem lógica de "descoberta de provedor disponível"), só o clique resulta no redirect de erro.

## 17. Conexão com o GitHub App (Sprint 10.1, ADR-068/ADR-072)

`POST /workspaces/{workspace_id}/integrations/github/connect` → instalação no GitHub → `GET /integrations/github/setup`. O risco central deste fluxo é ligar ao workspace a instalação de uma organização que não é de quem está conectando, o que faria os eventos de PR dessa organização (títulos, branches, autores) chegarem a outro tenant. As defesas, em ordem:

- **`state` no servidor, de uso único**: o `connect` (com `require_permission(workspace.manage_integrations)`) gera 256 bits aleatórios e grava no Redis, sob o hash SHA-256 do valor, o par `workspace_id`/`user_id`, com 10 minutos de vida. O retorno consome o registro com `GETDEL`. O workspace nunca vem da URL de retorno.
- **`state` preso ao navegador que começou**: o mesmo valor vai num cookie `github_connect_state` (`HttpOnly`, `SameSite=Lax`, `Path=/api/v1/integrations/github`, `Secure` em produção), e o retorno exige que query e cookie batam (`secrets.compare_digest`). Sem isso, alguém poderia gerar um `state` para o próprio workspace e mandar o link de instalação ao dono de outra organização: quem concluísse a instalação ligaria a própria organização ao workspace do atacante.
- **Prova de posse da instalação**: o app pede "Request user authorization (OAuth) during installation", então o retorno traz um `code`. O backend troca esse `code` por um token de usuário e só aceita o `installation_id` se ele aparecer em `GET /user/installations` desse token. Trocar o número na URL pelo de outra organização dá `github_installation_not_accessible`. O token de usuário vive só nessa requisição e é revogado em seguida (`DELETE /applications/{client_id}/token`, melhor esforço).
- **Permissão conferida de novo no retorno**: o `state` vale por até 10 minutos depois do `require_permission` do `connect`, então o service volta a checar `workspace.manage_integrations` (com overrides) para o `user_id` do `state` antes de gravar. Quem foi removido ou rebaixado nesse intervalo não conclui a conexão.
- **Uma instalação, um workspace**: índice único parcial em `installation_id` (`docs/03-database.md` §6.9). Uma instalação já ligada a outro workspace dá `409 github_installation_already_connected`, a menos que esse workspace tenha sido excluído: aí a ligação antiga é desfeita e a nova segue.
- **Erros viram redirect, não JSON**: mesma exceção dos callbacks do login social (§16): `GET /integrations/github/setup` traduz qualquer `FlowDeskError` em `302` para `{FRONTEND_BASE_URL}/integrations/github/callback?error=<code>`. O `installation_id` da query é validado como inteiro ASCII de até 18 dígitos antes de qualquer uso, para não virar um 500 na coluna `BIGINT`.
- **Rate limit**: o retorno fica no mesmo grupo dos callbacks de OAuth (10/min por IP, §6), porque também troca um `code` com o GitHub.
- **Nada do GitHub é guardado além do necessário**: só `installation_id`, login e tipo da conta e `suspended_at`. Nenhum token do GitHub é persistido nesta sprint.

## 18. Webhook do GitHub (Sprint 10.2, ADR-069/ADR-073)

`POST /webhooks/github` é a única rota do sistema chamada por uma máquina de terceiros e a única rota de escrita sem JWT. É uma exceção registrada a `CLAUDE.md` §4 (não fica sob `/workspaces/{workspace_id}`) e §10 (não usa `require_permission`): o GitHub não conhece workspaces nem usuários do FlowDesk.

- **Autenticação por HMAC**: `verify_github_webhook` lê o corpo **bruto** e compara `X-Hub-Signature-256` (`sha256=<hex>`) com o HMAC-SHA256 do corpo sob `GITHUB_WEBHOOK_SECRET`, via `hmac.compare_digest`. Nada do corpo é interpretado como JSON antes disso. Sem segredo configurado, toda entrega é recusada (401) — nenhuma pode ser autêntica.
- **Tenant derivado de dado assinado**: o workspace sai do `installation.id` do corpo, resolvido contra `github_installations` (§17). O valor é confiável porque está dentro de um corpo assinado com um segredo que só o GitHub e o FlowDesk conhecem. Instalação desconhecida não afeta nenhum workspace (`IGNORED`).
- **Limite de corpo antes do HMAC**: `GITHUB_WEBHOOK_MAX_BODY_BYTES` (default 1 MB), checado pelo `Content-Length` declarado e de novo durante a leitura por streaming — um corpo grande demais, com ou sem `Content-Length`, é recusado sem ser carregado inteiro na memória.
- **Idempotência**: `X-GitHub-Delivery` é a chave primária de `github_webhook_deliveries`, gravada com `INSERT ... ON CONFLICT DO NOTHING` na mesma transação do efeito. Um reenvio (manual ou via API do GitHub) devolve o resultado da primeira vez sem reaplicar o efeito, e dois reenvios simultâneos serializam no índice.
- **Rejeição sem detalhe**: assinatura ausente, malformada ou divergente dão o mesmo `invalid_webhook_signature`.
- **Vínculo de PR restrito ao tenant da instalação (Sprint 10.3)**: o `FD-123` do texto de um PR é procurado só entre as issues ativas do workspace dono da instalação. O prefixo `FD` é igual em todos os workspaces, então o mesmo texto citando `FD-1` nunca alcança a `FD-1` de outro tenant (teste de contrato com dois workspaces). A leitura dos vínculos (`GET .../issues/{issue_id}/github-links`) exige `issue.read` e expõe só o que o próprio PR já mostra no GitHub (título, repositório, autor, branch).
- **Automação de status sem RBAC do autor do merge (Sprint 10.4, ADR-070)**: a mudança de status vinda de um PR passa por `IssueService.apply_automation_transition`, separado de `update`, e não checa `issue.change_status` de quem fez o merge. Quem autoriza a mudança é quem configurou a regra (`workspace.manage_integrations`); o caminho de `update` continua sem nenhuma exceção ao RBAC. A automação nunca tira uma issue de `COMPLETED`/`CANCELED`. O autor só é atribuído a um membro quando ele entrou no FlowDesk com a mesma conta do GitHub (`OAuthIdentity`); login ou e-mail iguais não provam nada, e sem esse vínculo a atividade fica sem autor, marcada `GITHUB`.
- **Formato validado só para o evento tratado**: o formato de `pull_request` é exigido apenas quando `X-GitHub-Event` é `pull_request`; outros eventos que também carregam um `pull_request` não viram 422.
- **Logs sem segredo**: `github_webhook_received`/`github_webhook_signature_invalid` registram `delivery_id` (truncado a 64 caracteres), evento, ação, instalação, workspace e resultado — nunca o corpo nem a assinatura (`CLAUDE.md` §9).
- **Risco aceito**: o GitHub não reenvia sozinho uma entrega que falhou (backend fora do ar, cold start acima dos 10 s de prazo). O reenvio manual entra no runbook na Sprint 10.5 (ADR-069).
