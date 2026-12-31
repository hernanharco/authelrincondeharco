"""
Migraciones idempotentes para bases de datos ya existentes.

`Base.metadata.create_all` (ver `main.py`) crea tablas que faltan, pero NO
agrega columnas a tablas que ya existen. Por eso las columnas nuevas de
`users` se agregan acá: detectar y agregar sólo lo que falta, de modo que
reejecutar en cada arranque sea seguro y no toque las filas existentes.

No reemplaza a Alembic (`entrypoint.sh` intenta `alembic upgrade head` y hoy
no está configurado); es la red de seguridad para que un deploy no arranque
con un modelo que pide columnas inexistentes.
"""

import logging
from typing import List, Optional, Sequence, Tuple

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger("authCore.migrations")

USERS_TABLE = "users"
AUDIT_TABLE = "admin_audit_events"
CELEBRATIONS_TABLE = "celebrations"

# (columna, tipo DDL). Agregar acá las columnas nuevas de `users`.
USER_COLUMNS: Sequence[Tuple[str, str]] = (
    ("request_country", "VARCHAR(2)"),
    ("request_city", "VARCHAR(128)"),
    ("request_region", "VARCHAR(128)"),
    ("approval_notified_at", "TIMESTAMP WITH TIME ZONE"),
    # Feature holiday-greetings (S4): fecha de nacimiento y marca del
    # saludo automático anual de cumpleaños.
    ("birth_date", "DATE"),
    ("birthday_notified_at", "TIMESTAMP WITH TIME ZONE"),
)

# Seed del catálogo base de felicitaciones (S1): (name, slug, month, day,
# message, is_birthday). `month`/`day` NULL en la festividad de cumpleaños.
# Los mensajes son texto fijo en español, sin comillas simples (viajan
# dentro de un INSERT literal).
# (name, slug, month, day, message, is_birthday) de una festividad base.
CelebrationSeedRow = Tuple[str, str, Optional[int], Optional[int], str, bool]
BASE_CELEBRATIONS: Sequence[CelebrationSeedRow] = (
    (
        "Navidad",
        "navidad",
        12,
        25,
        "¡Feliz Navidad! Que la paz y la alegría llenen tu hogar en esta fecha tan especial.",
        False,
    ),
    (
        "Año Nuevo",
        "ano-nuevo",
        1,
        1,
        "¡Feliz Año Nuevo! Que este nuevo año te traiga salud, éxitos y muchos motivos para sonreír.",
        False,
    ),
    (
        "Cumpleaños",
        "cumpleanos",
        None,
        None,
        "¡Feliz cumpleaños! Que tu día esté lleno de amor, celebración y buenas sorpresas.",
        True,
    ),
)


def _celebration_seed_statements(sync_conn: Connection) -> List[str]:
    """
    INSERT idempotente de las 3 festividades base por `slug` (S1).

    `ON CONFLICT (slug) DO NOTHING`: reejecutar en cada arranque nunca
    duplica ni sobreescribe filas (tampoco las que un admin creó).

    En Postgres la tabla va calificada con el esquema efectivo (el
    `search_path` del motor → `authharco`), igual que `admin_audit_events`;
    SQLite (solo suite de tests) no admite nombres calificados → sin
    calificar. El `ON CONFLICT (slug)` es portable: SQLite ≥ 3.24 y
    PostgreSQL lo soportan igual.
    """
    if sync_conn.dialect.name == "postgresql":
        schema = inspect(sync_conn).default_schema_name
        table = f"{schema}.{CELEBRATIONS_TABLE}"
    else:
        table = CELEBRATIONS_TABLE

    rows = []
    for name, slug, month, day, message, is_birthday in BASE_CELEBRATIONS:
        month_sql = "NULL" if month is None else str(month)
        day_sql = "NULL" if day is None else str(day)
        rows.append(
            f"('{name}', '{slug}', {month_sql}, {day_sql}, "
            f"'{message}', {'TRUE' if is_birthday else 'FALSE'}, TRUE)"
        )

    values = ",\n    ".join(rows)
    return [
        (
            f"INSERT INTO {table} "
            "(name, slug, month, day, message, is_birthday, is_active)\n"
            f"    VALUES\n    {values}\n"
            "    ON CONFLICT (slug) DO NOTHING"
        )
    ]


def _audit_ddl_statements(sync_conn: Connection) -> List[str]:
    """
    DDL idempotente de `admin_audit_events` + sus 3 índices (S1).

    `create_all` ya crea la tabla que falta, pero el spec pide además este
    DDL de red de seguridad para que una BD existente la tenga aunque
    `create_all` no llegue a correr. Todo con `IF NOT EXISTS`: reejecutar
    en cada arranque es seguro.

    En Postgres va calificado con el esquema efectivo (el `search_path` del
    motor → `authharco`). SQLite (solo suite de tests) no admite nombres
    calificados en `REFERENCES` ni en el nombre del índice: ahí sin calificar.
    """
    if sync_conn.dialect.name == "postgresql":
        schema = inspect(sync_conn).default_schema_name

        def q(name: str) -> str:
            return f"{schema}.{name}"
    else:

        def q(name: str) -> str:
            return name

    return [
        f"""CREATE TABLE IF NOT EXISTS {q(AUDIT_TABLE)} (
    id VARCHAR(36) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    actor_user_id INTEGER,
    actor_email TEXT,
    actor_role VARCHAR(20),
    action TEXT NOT NULL,
    target_user_id INTEGER,
    target_user_email VARCHAR(255),
    target_tenant_id VARCHAR(36),
    target_tenant_slug VARCHAR(50),
    details JSON,
    ip VARCHAR(45),
    PRIMARY KEY (id),
    FOREIGN KEY(actor_user_id) REFERENCES {q(USERS_TABLE)}(id) ON DELETE SET NULL
)""",
        # PostgreSQL: el nombre del índice NO admite calificación de esquema
        # (CREATE INDEX authharco.ix_x → error de sintaxis); el índice nace en
        # el esquema de la tabla calificada del ON.
        (
            "CREATE INDEX IF NOT EXISTS ix_admin_audit_events_created_at "
            f"ON {q(AUDIT_TABLE)} (created_at DESC)"
        ),
        (
            "CREATE INDEX IF NOT EXISTS ix_admin_audit_events_target_tenant_id "
            f"ON {q(AUDIT_TABLE)} (target_tenant_id)"
        ),
        (
            "CREATE INDEX IF NOT EXISTS ix_admin_audit_events_target_user_id "
            f"ON {q(AUDIT_TABLE)} (target_user_id)"
        ),
    ]


def _existing_columns(sync_conn: Connection, table: str) -> List[str]:
    inspector = inspect(sync_conn)
    if table not in inspector.get_table_names():
        return []
    return [column["name"] for column in inspector.get_columns(table)]


def _sync_apply(sync_conn: Connection) -> List[str]:
    # Tabla de auditoría (S1): IF NOT EXISTS, corre en cada arranque.
    table_missing = AUDIT_TABLE not in inspect(sync_conn).get_table_names()
    for statement in _audit_ddl_statements(sync_conn):
        sync_conn.execute(text(statement))
    if table_missing:
        logger.info("Tabla %s creada (DDL idempotente)", AUDIT_TABLE)

    existing = set(_existing_columns(sync_conn, USERS_TABLE))

    # Seed del catálogo base de felicitaciones (S1): idempotente por slug.
    # Si la tabla aún no existe (create_all no corrió), se omite con log:
    # la creará `create_all` y el próximo arranque completa el seed.
    if CELEBRATIONS_TABLE in inspect(sync_conn).get_table_names():
        for statement in _celebration_seed_statements(sync_conn):
            sync_conn.execute(text(statement))
    else:
        logger.info(
            "Tabla %s ausente: seed omitido (create_all la creará)",
            CELEBRATIONS_TABLE,
        )

    if not existing:
        # Sin tabla no hay nada que migrar: create_all la crea completa.
        return []

    added: List[str] = []
    for column, ddl_type in USER_COLUMNS:
        if column in existing:
            continue
        sync_conn.execute(
            text(f"ALTER TABLE {USERS_TABLE} ADD COLUMN {column} {ddl_type}")
        )
        added.append(column)
    return added


async def apply_idempotent_migrations(conn: AsyncConnection) -> List[str]:
    """
    Crea `admin_audit_events` si falta (S1) y agrega las columnas
    faltantes de `users`.

    Returns:
        Nombres de las columnas efectivamente agregadas (vacío si no faltaba
        ninguna, que es el caso normal en cada arranque posterior al primero).
        La creación de la tabla no se retorna: se loguea en `_sync_apply`
        vía logger (el contrato de retorno es de columnas de `users`).
    """
    added = await conn.run_sync(_sync_apply)
    if added:
        logger.info("Columnas agregadas a %s: %s", USERS_TABLE, ", ".join(added))
    return added
