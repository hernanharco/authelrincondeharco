"""
Modelos de datos — registrados aquí para que Base.metadata los conozca.
Importar este módulo en main.py antes de create_all() asegura que
todas las tablas se creen correctamente.
"""
from app.models.audit_event import AuditEvent
from app.models.celebration import Celebration
from app.models.company_profile import CompanyProfile
from app.models.device_credential import DeviceCredential
from app.models.login_challenge import LoginChallenge
from app.models.module import Module
from app.models.tenant import Tenant
from app.models.tenant_module import TenantModule
from app.models.user import User
from app.models.user_session import UserSession
from app.models.user_tenant import UserTenant

__all__ = [
    "AuditEvent",
    "Celebration",
    "User",
    "CompanyProfile",
    "Tenant",
    "Module",
    "TenantModule",
    "UserTenant",
    "UserSession",
    "DeviceCredential",
    "LoginChallenge",
]
