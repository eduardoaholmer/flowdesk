"""Guarda da purga dos sandboxes (ADR-078, Decisão 6). A ordem de DELETE é uma lista
escrita à mão em `features/demo/repository.py`; uma tabela nova que aponte para
workspaces ou usuários e não entre nela faria a purga falhar com violação de FK (toda
FK do schema é `RESTRICT`), ou deixaria linha órfã de um sandbox para trás."""

import src.db.models_registry  # noqa: F401  (popula o metadata com todas as tabelas)
from sqlalchemy import Table
from src.db.base import Base
from src.features.demo.repository import USER_PURGE_STEPS, WORKSPACE_PURGE_STEPS

PURGE_ORDER = [table for table, _, _ in (*WORKSPACE_PURGE_STEPS, *USER_PURGE_STEPS)]
# `users` também é raiz, mas só entra depois: linhas de workspace apontam para usuários.
ROOTS = {"workspaces", "users"}


def _referenced_tables(table: Table) -> set[str]:
    return {fk.column.table.name for fk in table.foreign_keys} - {table.name}


def _tables_reaching_roots() -> set[str]:
    """Toda tabela com caminho de FK até `workspaces` ou `users`: linhas dela podem
    pertencer a um sandbox."""
    tables = Base.metadata.tables
    reaching = set(ROOTS)
    changed = True
    while changed:
        changed = False
        for name, table in tables.items():
            if name not in reaching and _referenced_tables(table) & reaching:
                reaching.add(name)
                changed = True
    return reaching


def test_every_table_holding_sandbox_rows_is_purged() -> None:
    missing = _tables_reaching_roots() - set(PURGE_ORDER)

    assert not missing, f"Tabelas fora da purga da demo: {sorted(missing)}"


def test_purge_steps_name_existing_tables() -> None:
    unknown = set(PURGE_ORDER) - set(Base.metadata.tables)

    assert not unknown


def test_children_are_purged_before_the_tables_they_reference() -> None:
    position = {name: PURGE_ORDER.index(name) for name in PURGE_ORDER}
    for name in PURGE_ORDER:
        for parent in _referenced_tables(Base.metadata.tables[name]):
            assert position[name] < position[parent], f"{name} precisa sair antes de {parent}"


def test_steps_filter_by_columns_that_exist() -> None:
    tables = Base.metadata.tables
    for table_name, column_name, via in (*WORKSPACE_PURGE_STEPS, *USER_PURGE_STEPS):
        assert column_name in tables[table_name].c, (table_name, column_name)
        if via is not None:
            parent_name, parent_column = via
            assert parent_column in tables[parent_name].c, (parent_name, parent_column)
