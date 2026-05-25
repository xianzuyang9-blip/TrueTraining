from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, delete, update
from sqlalchemy.ext.asyncio import AsyncSession
import uuid

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from .health import HealthResponse
from ..models import tenant as tenant_model
from ..models import organization as org_model

from pydantic import BaseModel, Field, ConfigDict

async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session

router = APIRouter()

# ---------- Pydantic Schemas ----------
class TenantBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)

class TenantCreate(TenantBase):
    slug: str = Field(..., min_length=1, max_length=50)

class TenantOut(TenantBase):
    id: uuid.UUID
    model_config = ConfigDict(from_attributes=True)

class OrganizationBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    tenant_id: uuid.UUID

class OrganizationCreate(OrganizationBase):
    slug: str = Field(..., min_length=1, max_length=50)

class OrganizationOut(OrganizationBase):
    id: uuid.UUID
    model_config = ConfigDict(from_attributes=True)


# ---------- Tenant CRUD ----------
@router.post("/tenants", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreate,
    db: AsyncSession = Depends(get_tenant_db),
):
    # TODO: Add admin auth guard once auth service is fully implemented
    new_tenant = tenant_model.Tenant(
        name=payload.name,
        slug=payload.slug,
    )
    db.add(new_tenant)
    await db.flush()
    return new_tenant

@router.get("/tenants/{tenant_id}", response_model=TenantOut)
async def get_tenant(
    tenant_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
):
    result = await db.execute(select(tenant_model.Tenant).where(tenant_model.Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant

@router.put("/tenants/{tenant_id}", response_model=TenantOut)
async def update_tenant(
    tenant_id: uuid.UUID,
    payload: TenantCreate,
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = (
        update(tenant_model.Tenant)
        .where(tenant_model.Tenant.id == tenant_id)
        .values(name=payload.name, slug=payload.slug)
        .returning(tenant_model.Tenant)
    )
    result = await db.execute(stmt)
    updated = result.fetchone()
    if not updated:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return updated[0]

@router.delete("/tenants/{tenant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tenant(
    tenant_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = delete(tenant_model.Tenant).where(tenant_model.Tenant.id == tenant_id)
    await db.execute(stmt)
    return None

# ---------- Organization CRUD ----------
@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    # Ensure tenant mismatch is prevented by RLS; still validate ownership
    if payload.tenant_id != tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID mismatch")
    new_org = org_model.Organization(
        name=payload.name,
        tenant_id=payload.tenant_id,
        slug=payload.slug,
    )
    db.add(new_org)
    await db.flush()
    return new_org

@router.get("/organizations/{org_id}", response_model=OrganizationOut)
async def get_organization(
    org_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    result = await db.execute(select(org_model.Organization).where(org_model.Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    return org


