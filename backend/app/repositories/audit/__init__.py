"""Lectura de eventos de auditoría (admin-audit-log, S3)."""
from app.repositories.audit.AuditRepository import AuditRepository

__all__ = ["AuditRepository"]
