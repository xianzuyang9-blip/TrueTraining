from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, delete, update
from sqlalchemy.ext.asyncio import AsyncSession
import uuid

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from .health import HealthResponse
from ..models import tenant as tenant_model
from ..models import organization as org_model
from ..models import user as user_model
from pydantic import BaseModel, Field

router = APIRouter()

# ---------- Pydantic Schemas ----------
class TenantBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)

class TenantCreate(TenantBase):
    pass

class TenantOut(TenantBase):
    id: uuid.UUID
    class Config:
        from_attributes = True

class OrganizationBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    tenant_id: uuid.UUID

class OrganizationCreate(OrganizationBase):
    pass

class OrganizationOut(OrganizationBase):
    id: uuid.UUID
    class Config:
        from_attributes = True

class UserBase(BaseModel):
    email: str
    full_name: str | None = None
    tenant_id: uuid.UUID
    organization_id: uuid.UUID

class UserCreate(UserBase):
    password_hash: str

class UserOut(UserBase):
    id: uuid.UUID
    class Config:
        from_attributes = True

# ---------- Tenant CRUD ----------
@router.post("/tenants", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreate,
    db: AsyncSession = Depends(lambda: get_db()),
):
    new_tenant = tenant_model.Tenant(**payload.dict())
    db.add(new_tenant)
    await db.flush()
    return new_tenant

@router.get("/tenants/{tenant_id}", response_model=TenantOut)
async def get_tenant(
    tenant_id: uuid.UUID,
    db: AsyncSession = Depends(lambda: get_db()),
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
    db: AsyncSession = Depends(lambda: get_db()),
):
    stmt = (
        update(tenant_model.Tenant)
        .where(tenant_model.Tenant.id == tenant_id)
        .values(**payload.dict())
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
    db: AsyncSession = Depends(lambda: get_db()),
):
    stmt = delete(tenant_model.Tenant).where(tenant_model.Tenant.id == tenant_id)
    await db.execute(stmt)
    return None

# ---------- Organization CRUD ----------
@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    # Ensure tenant mismatch is prevented by RLS; still validate ownership
    if payload.tenant_id != tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID mismatch")
    new_org = org_model.Organization(**payload.dict())
    db.add(new_org)
    await db.flush()
    return new_org

@router.get("/organizations/{org_id}", response_model=OrganizationOut)
async def get_organization(
    org_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    result = await db.execute(select(org_model.Organization).where(org_model.Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    return org

# ---------- User CRUD ----------
@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    if payload.tenant_id != tenant_id:
        raise HTTPException(status_code=400, detail="Tenant ID mismatch")
    new_user = user_model.User(**payload.dict())
    db.add(new_user)
    await db.flush()
    return new_user

@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(
    user_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    result = await db.execute(select(user_model.User).where(user_model.User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user
