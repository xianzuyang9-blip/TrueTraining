"""
auth-service/app/models/tenant.py

FIX(high) P1-B: Removed the duplicate Tenant ORM class that registered
__tablename__ = 'tenants' against shared.db.session.Base, colliding with
the workspace-service Tenant model on the same Base. SQLAlchemy raises a
hard InvalidRequestError at import time when two mapped classes share the
same table name on the same metadata — crashing startup for any service
that imports both models (directly or transitively).

Workspace-service is the canonical owner of the tenants table — it is
responsible for creating and managing tenants. Auth-service only reads
tenants (to resolve a slug at login/register time) so it is correct for
it to import the model rather than redefine it.

Column alignment: the previous definition used 'display_name' which does
not exist in the actual DB migration. The canonical column is 'name'
(String(255), not nullable) as defined in workspace-service's migration
and ORM model. All auth-service queries that referenced 'display_name'
would have failed silently or raised at runtime.

The users relationship is intentionally not re-declared here — it lives
on the canonical Tenant model in workspace-service. Auth-service accesses
users via the User model's tenant_id FK, not via the relationship.
"""

# Re-export the canonical Tenant model from workspace-service so that
# existing imports of the form:
#
#   from ..models import Tenant
#   from ..models.tenant import Tenant
#
# continue to work without change in auth-service route handlers.
#
# workspace-service owns the table; auth-service is a read-only consumer.
from services.workspace_service.app.models.tenant import Tenant  # noqa: F401

__all__ = ["Tenant"]
