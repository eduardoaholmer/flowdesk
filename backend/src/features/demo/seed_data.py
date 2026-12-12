"""Conteúdo do sandbox da demo pública (ADR-078, Decisão 8): um time de produto
fictício construindo "Pulso", app de agendamento para clínicas.

Só dados, sem I/O nem regra: `seed.py` monta os models a partir daqui. Toda data é
relativa ao momento da criação (`created_days_ago`, `due_in_days`...), para o sandbox
parecer vivo no dia em que for aberto, não no dia em que este arquivo foi escrito.

Referências entre registros usam `ref` (string local a este arquivo), não ids: os
UUIDs só existem quando `seed.py` monta o grafo. `tests/unit/features/demo` confere
que toda referência aponta para um registro que existe.
"""

from dataclasses import dataclass

from src.features.issues.models import IssuePriority
from src.features.workspaces.models import WorkspaceRole

VISITOR_REF = "visitor"


@dataclass(frozen=True)
class SeedPerson:
    ref: str
    name: str
    # Parte local do e-mail — é também o handle de menção (`@ana.ribeiro`), que é como
    # `CommentService` resolve menções.
    handle: str
    role: WorkspaceRole


@dataclass(frozen=True)
class SeedLabel:
    ref: str
    name: str
    color: str
    description: str | None = None


@dataclass(frozen=True)
class SeedProject:
    ref: str
    name: str
    key: str
    icon: str
    color: str
    description: str
    lead: str
    members: tuple[str, ...]
    target_in_days: int | None = None


@dataclass(frozen=True)
class SeedIssue:
    """`status` é o nome de um dos status padrão (`DEFAULT_WORKFLOW_STATES`). A issue
    nasce em Backlog e anda pelo board até `status`; `moved_by` é quem fez a última
    mudança (por padrão, o responsável ou, sem responsável, quem criou). Quando
    `moved_by` não é o responsável, o responsável recebe a notificação de mudança de
    status, como `IssueService` faria."""

    ref: str
    title: str
    status: str
    priority: IssuePriority
    creator: str
    created_days_ago: float
    last_change_days_ago: float | None = None
    assignee: str | None = None
    project: str | None = None
    labels: tuple[str, ...] = ()
    estimate: int | None = None
    due_in_days: int | None = None
    parent: str | None = None
    moved_by: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class SeedComment:
    issue: str
    author: str
    body: str
    days_ago: float


WORKSPACE_NAME = "Pulso"
WORKSPACE_DESCRIPTION = "Time de produto do Pulso, app de agendamento para clínicas."
WORKSPACE_CREATED_DAYS_AGO = 30
# Notificação mais antiga que isto já aparece como lida, como numa caixa de entrada real.
NOTIFICATION_READ_AFTER_DAYS = 2

PEOPLE: tuple[SeedPerson, ...] = (
    SeedPerson(VISITOR_REF, "Visitante", "visitante", WorkspaceRole.OWNER),
    SeedPerson("diego", "Diego Alves", "diego.alves", WorkspaceRole.ADMIN),
    SeedPerson("ana", "Ana Ribeiro", "ana.ribeiro", WorkspaceRole.MEMBER),
    SeedPerson("bruno", "Bruno Costa", "bruno.costa", WorkspaceRole.MEMBER),
    SeedPerson("carla", "Carla Mendes", "carla.mendes", WorkspaceRole.MEMBER),
)

LABELS: tuple[SeedLabel, ...] = (
    SeedLabel("bug", "Bug", "#EF4444", "Algo que deveria funcionar e não funciona."),
    SeedLabel("feature", "Feature", "#8B5CF6", "Funcionalidade nova."),
    SeedLabel("improvement", "Melhoria", "#3B82F6"),
    SeedLabel("design", "Design", "#EC4899"),
    SeedLabel("backend", "Backend", "#10B981"),
    SeedLabel("frontend", "Frontend", "#F59E0B"),
    SeedLabel("infra", "Infra", "#64748B"),
    SeedLabel("tech_debt", "Débito técnico", "#A16207"),
)

PROJECTS: tuple[SeedProject, ...] = (
    SeedProject(
        ref="booking",
        name="Agendamento online",
        key="AO",
        icon="📅",
        color="#3B82F6",
        description="Pacientes marcam, remarcam e cancelam consultas sem ligar para a clínica.",
        lead="diego",
        members=(VISITOR_REF, "diego", "ana", "bruno", "carla"),
        target_in_days=21,
    ),
    SeedProject(
        ref="mobile",
        name="App mobile v2",
        key="APP",
        icon="📱",
        color="#8B5CF6",
        description="Nova versão do app com tela inicial redesenhada e modo escuro.",
        lead="carla",
        members=(VISITOR_REF, "carla", "ana"),
        target_in_days=45,
    ),
    SeedProject(
        ref="payments",
        name="Pagamentos",
        key="PAG",
        icon="💳",
        color="#10B981",
        description="Pix e cartão no momento do agendamento, com conciliação automática.",
        lead="bruno",
        members=(VISITOR_REF, "bruno", "diego"),
        target_in_days=30,
    ),
    SeedProject(
        ref="infra",
        name="Infra e observabilidade",
        key="INF",
        icon="🛠️",
        color="#64748B",
        description="Alertas, backups e o caminho até alta disponibilidade.",
        lead="bruno",
        members=(VISITOR_REF, "bruno"),
    ),
)

_P = IssuePriority

ISSUES: tuple[SeedIssue, ...] = (
    # Agendamento online
    SeedIssue(
        ref="public_page",
        title="Página pública de agendamento por clínica",
        status="In Progress",
        priority=_P.HIGH,
        creator="diego",
        created_days_ago=12,
        last_change_days_ago=4,
        assignee=VISITOR_REF,
        moved_by="diego",
        project="booking",
        labels=("feature", "frontend"),
        estimate=5,
        due_in_days=3,
        description=(
            "Cada clínica ganha um link público (`pulso.app/c/<clinica>`) onde o "
            "paciente escolhe profissional, dia e horário.\n\n"
            "**Critérios de aceite**\n"
            "- Mostra só horários livres, no fuso da clínica\n"
            "- Funciona sem login do paciente\n"
            "- Carrega em menos de 2s no 4G"
        ),
    ),
    SeedIssue(
        ref="slot_picker",
        title="Seletor de horários disponíveis",
        status="In Review",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=10,
        last_change_days_ago=1,
        assignee="carla",
        project="booking",
        labels=("frontend",),
        estimate=3,
        parent="public_page",
    ),
    SeedIssue(
        ref="booking_email",
        title="Confirmação por e-mail após agendar",
        status="Todo",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=10,
        last_change_days_ago=8,
        assignee="bruno",
        project="booking",
        labels=("backend",),
        estimate=2,
        parent="public_page",
    ),
    SeedIssue(
        ref="empty_slots",
        title="Estado vazio quando não há horários",
        status="Done",
        priority=_P.LOW,
        creator="ana",
        created_days_ago=11,
        last_change_days_ago=6,
        assignee="ana",
        project="booking",
        labels=("design",),
        estimate=1,
        parent="public_page",
    ),
    SeedIssue(
        ref="holidays",
        title="Bloquear horários em feriados nacionais",
        status="Todo",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=6,
        last_change_days_ago=5,
        assignee="bruno",
        project="booking",
        labels=("feature", "backend"),
        estimate=3,
        due_in_days=10,
    ),
    SeedIssue(
        ref="timezone_bug",
        title="Fuso horário errado em clínicas fora de Brasília",
        status="In Progress",
        priority=_P.URGENT,
        creator="bruno",
        created_days_ago=3,
        last_change_days_ago=2,
        assignee=VISITOR_REF,
        project="booking",
        labels=("bug", "backend"),
        estimate=2,
        due_in_days=-1,
        description=(
            "Clínicas em Manaus e Cuiabá veem os horários uma hora adiantados.\n\n"
            "**Como reproduzir**\n"
            "1. Configurar a clínica com fuso `America/Manaus`\n"
            "2. Abrir a página pública de agendamento\n"
            "3. O primeiro horário aparece às 9h, mas a clínica abre às 8h"
        ),
    ),
    SeedIssue(
        ref="whatsapp",
        title="Lembrete por WhatsApp 24h antes da consulta",
        status="Backlog",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=15,
        project="booking",
        labels=("feature",),
        estimate=5,
    ),
    SeedIssue(
        ref="reschedule",
        title="Reagendamento pelo próprio paciente",
        status="Todo",
        priority=_P.HIGH,
        creator="diego",
        created_days_ago=8,
        last_change_days_ago=7,
        assignee="carla",
        project="booking",
        labels=("feature", "frontend"),
        estimate=5,
        due_in_days=14,
    ),
    SeedIssue(
        ref="cancel_prototype",
        title="Protótipo do fluxo de cancelamento",
        status="Done",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=18,
        last_change_days_ago=13,
        assignee="ana",
        project="booking",
        labels=("design",),
        estimate=2,
    ),
    SeedIssue(
        ref="double_booking",
        title="Duplo agendamento no mesmo horário sob concorrência",
        status="Done",
        priority=_P.URGENT,
        creator="carla",
        created_days_ago=16,
        last_change_days_ago=14,
        assignee="bruno",
        project="booking",
        labels=("bug", "backend"),
        estimate=3,
    ),
    # App mobile v2
    SeedIssue(
        ref="home_screen",
        title="Nova tela inicial com próximas consultas",
        status="In Review",
        priority=_P.HIGH,
        creator="carla",
        created_days_ago=9,
        last_change_days_ago=1,
        assignee="ana",
        project="mobile",
        labels=("design", "frontend"),
        estimate=3,
        due_in_days=2,
    ),
    SeedIssue(
        ref="biometrics",
        title="Login com biometria",
        status="Backlog",
        priority=_P.LOW,
        creator="carla",
        created_days_ago=20,
        project="mobile",
        labels=("feature", "frontend"),
        estimate=3,
    ),
    SeedIssue(
        ref="dark_mode",
        title="Modo escuro",
        status="In Progress",
        priority=_P.MEDIUM,
        creator="ana",
        created_days_ago=7,
        last_change_days_ago=3,
        assignee="carla",
        project="mobile",
        labels=("improvement", "frontend"),
        estimate=3,
    ),
    SeedIssue(
        ref="android_crash",
        title="Crash ao abrir notificação com o app fechado (Android 14)",
        status="Todo",
        priority=_P.HIGH,
        creator="carla",
        created_days_ago=2,
        last_change_days_ago=1.5,
        assignee=VISITOR_REF,
        moved_by="carla",
        project="mobile",
        labels=("bug", "frontend"),
        estimate=2,
        due_in_days=4,
    ),
    SeedIssue(
        ref="onboarding_copy",
        title="Revisar textos do onboarding",
        status="Done",
        priority=_P.LOW,
        creator="ana",
        created_days_ago=14,
        last_change_days_ago=10,
        assignee="diego",
        project="mobile",
        labels=("improvement", "design"),
        estimate=1,
    ),
    SeedIssue(
        ref="testflight",
        title="Publicar beta fechado na TestFlight",
        status="Todo",
        priority=_P.MEDIUM,
        creator="carla",
        created_days_ago=5,
        last_change_days_ago=4,
        assignee="carla",
        project="mobile",
        estimate=1,
        due_in_days=12,
    ),
    # Pagamentos
    SeedIssue(
        ref="gateway",
        title="Integração com gateway de pagamento (Pix e cartão)",
        status="In Progress",
        priority=_P.HIGH,
        creator="diego",
        created_days_ago=13,
        last_change_days_ago=5,
        assignee="bruno",
        project="payments",
        labels=("feature", "backend"),
        estimate=8,
        due_in_days=9,
    ),
    SeedIssue(
        ref="payment_webhook",
        title="Webhook de confirmação de pagamento",
        status="In Progress",
        priority=_P.HIGH,
        creator="bruno",
        created_days_ago=11,
        last_change_days_ago=2,
        assignee="bruno",
        project="payments",
        labels=("backend",),
        estimate=3,
        parent="gateway",
    ),
    SeedIssue(
        ref="checkout",
        title="Tela de checkout no app",
        status="Todo",
        priority=_P.MEDIUM,
        creator="bruno",
        created_days_ago=11,
        last_change_days_ago=9,
        assignee="carla",
        project="payments",
        labels=("frontend",),
        estimate=3,
        parent="gateway",
    ),
    SeedIssue(
        ref="reconciliation",
        title="Conciliação diária de transações",
        status="Backlog",
        priority=_P.MEDIUM,
        creator="bruno",
        created_days_ago=11,
        project="payments",
        labels=("backend",),
        estimate=5,
        parent="gateway",
    ),
    SeedIssue(
        ref="receipt",
        title="Emitir recibo em PDF após o pagamento",
        status="Backlog",
        priority=_P.LOW,
        creator="diego",
        created_days_ago=9,
        project="payments",
        labels=("feature", "backend"),
        estimate=3,
    ),
    SeedIssue(
        ref="refund_policy",
        title="Definir política de reembolso com o jurídico",
        status="Todo",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=4,
        last_change_days_ago=3,
        assignee=VISITOR_REF,
        moved_by="diego",
        project="payments",
        estimate=1,
        due_in_days=6,
    ),
    SeedIssue(
        ref="rounding_bug",
        title="Centavos arredondados errado no relatório mensal",
        status="In Review",
        priority=_P.HIGH,
        creator="diego",
        created_days_ago=2,
        last_change_days_ago=0.2,
        assignee=VISITOR_REF,
        moved_by="bruno",
        project="payments",
        labels=("bug", "backend"),
        estimate=1,
    ),
    # Infra e observabilidade
    SeedIssue(
        ref="alerts",
        title="Alertas de erro 5xx no canal do time",
        status="Done",
        priority=_P.MEDIUM,
        creator="bruno",
        created_days_ago=19,
        last_change_days_ago=15,
        assignee="bruno",
        project="infra",
        labels=("infra",),
        estimate=2,
    ),
    SeedIssue(
        ref="read_replica",
        title="Migrar o banco para uma instância com réplica de leitura",
        status="Backlog",
        priority=_P.MEDIUM,
        creator="bruno",
        created_days_ago=21,
        project="infra",
        labels=("infra",),
        estimate=8,
    ),
    SeedIssue(
        ref="vulnerable_deps",
        title="Atualizar dependências com vulnerabilidade conhecida",
        status="In Review",
        priority=_P.HIGH,
        creator="bruno",
        created_days_ago=5,
        last_change_days_ago=0.5,
        assignee=VISITOR_REF,
        moved_by="bruno",
        project="infra",
        labels=("infra", "tech_debt"),
        estimate=2,
    ),
    SeedIssue(
        ref="slow_ci",
        title="Build do CI passando de 10 minutos",
        status="Todo",
        priority=_P.LOW,
        creator="carla",
        created_days_ago=6,
        last_change_days_ago=5,
        assignee="bruno",
        project="infra",
        labels=("infra", "improvement"),
        estimate=3,
    ),
    SeedIssue(
        ref="backups",
        title="Backups diários com teste de restauração",
        status="Done",
        priority=_P.HIGH,
        creator="bruno",
        created_days_ago=17,
        last_change_days_ago=12,
        assignee="bruno",
        project="infra",
        labels=("infra",),
        estimate=3,
    ),
    # Sem projeto
    SeedIssue(
        ref="clinic_research",
        title="Pesquisa com 5 clínicas sobre o fluxo da recepção",
        status="Done",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=20,
        last_change_days_ago=16,
        assignee="ana",
        labels=("design",),
        estimate=2,
    ),
    SeedIssue(
        ref="roadmap",
        title="Atualizar o roadmap do trimestre",
        status="Done",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=12,
        last_change_days_ago=11,
        assignee="diego",
    ),
    SeedIssue(
        ref="csv_export",
        title="Exportar a agenda do dia em CSV",
        status="Canceled",
        priority=_P.LOW,
        creator="ana",
        created_days_ago=22,
        last_change_days_ago=10,
        moved_by="diego",
        labels=("feature", "backend"),
    ),
    SeedIssue(
        ref="google_calendar",
        title="Integração com Google Agenda",
        status="Backlog",
        priority=_P.MEDIUM,
        creator="diego",
        created_days_ago=10,
        labels=("feature",),
        estimate=5,
    ),
    SeedIssue(
        ref="public_api_docs",
        title="Documentar a API pública para parceiros",
        status="Todo",
        priority=_P.LOW,
        creator="diego",
        created_days_ago=7,
        last_change_days_ago=6,
        assignee=VISITOR_REF,
        moved_by="diego",
        labels=("improvement", "backend"),
        estimate=3,
        due_in_days=20,
    ),
)

COMMENTS: tuple[SeedComment, ...] = (
    SeedComment(
        "public_page",
        "diego",
        "@visitante consegue priorizar isso para fecharmos a sprint? É o pedido que mais "
        "aparece nas conversas com as clínicas.",
        3.8,
    ),
    SeedComment(
        "public_page",
        "ana",
        "Subi o protótipo atualizado com o estado de carregamento dos horários.",
        3,
    ),
    SeedComment(
        "timezone_bug",
        "bruno",
        "Reproduzi com uma clínica em Manaus: o horário é salvo com UTC-3 fixo. Dá para "
        "corrigir guardando o fuso da clínica e convertendo só na exibição.",
        2.5,
    ),
    SeedComment(
        "timezone_bug",
        "diego",
        "Três clínicas já abriram chamado sobre isso. Se precisar de ajuda para testar, me chama.",
        1,
    ),
    SeedComment(
        "home_screen",
        "carla",
        "Implementei com os cards do design system. @ana.ribeiro pode revisar o espaçamento "
        "no iPhone SE?",
        1.2,
    ),
    SeedComment(
        "home_screen",
        "ana",
        "Revisado! Só falta aumentar o contraste do horário da consulta.",
        0.9,
    ),
    SeedComment(
        "android_crash",
        "carla",
        "Acontece só quando o sistema encerrou o app. O stack trace está no canal do time. "
        "@visitante consegue olhar hoje?",
        0.6,
    ),
    SeedComment(
        "gateway",
        "bruno",
        "Sandbox do gateway configurado. Pix já funciona ponta a ponta em homologação.",
        4,
    ),
    SeedComment(
        "gateway",
        "diego",
        "Ótimo! Se apertar, cartão pode ficar para a segunda fase.",
        3.5,
    ),
    SeedComment(
        "rounding_bug",
        "diego",
        "@visitante um cliente reportou diferença de R$ 0,01 no fechamento do mês. O PR do "
        "Bruno parece resolver, só falta revisão.",
        0.15,
    ),
    SeedComment(
        "vulnerable_deps",
        "bruno",
        "PR aberto, falta revisão. Nenhuma mudança incompatível nas notas de versão.",
        0.5,
    ),
    SeedComment(
        "double_booking",
        "bruno",
        "Resolvido com lock por horário no banco. O teste dispara 50 agendamentos "
        "simultâneos no mesmo horário e só um passa.",
        14,
    ),
    SeedComment(
        "csv_export",
        "diego",
        "Cancelando: a integração com Google Agenda resolve o mesmo problema.",
        10,
    ),
    SeedComment(
        "dark_mode",
        "ana",
        "A paleta do modo escuro está no Figma, na página Dark.",
        5,
    ),
    SeedComment(
        "refund_policy",
        "diego",
        "Reunião com o jurídico marcada para quinta.",
        2,
    ),
)
