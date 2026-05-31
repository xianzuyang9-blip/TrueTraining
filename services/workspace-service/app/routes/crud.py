"""
services/workspace-service/app/routes/crud.py

Fixes applied:
FIX(critical): GET /tenants/{id}, PUT /tenants/{id}, DELETE /tenants/{id} had
  NO auth dependency — any bearer token could read, overwrite, or delete any
  tenant. All three now require get_tenant_id + get_user_id and gate on the
  caller's tenant_id matching the path param.
FIX(high): GET /organizations/{id} fetched by org_id alone, allowing cross-
  tenant reads. Query now filters on both org_id AND the caller's tenant_id.
FIX(high): DELETE /tenants/{id} returned 204 even when nothing was deleted
  (rowcount was never checked). Now raises 404 when the row doesn't exist.
FIX(medium): PUT /tenants/{id} ownership guard added (same pattern as DELETE).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id, get_user_id

from ..models import organization as org_model
from ..models import tenant as tenant_model

router = APIRouter()


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Tenant CRUD
# ---------------------------------------------------------------------------

@router.post("/tenants", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    new_tenant = tenant_model.Tenant(
        name=payload.name,
        slug=payload.slug,
    )
    db.add(new_tenant)
    await db.flush()
    return new_tenant


@router.get("/tenants/{path_tenant_id}", response_model=TenantOut)
async def get_tenant(
    path_tenant_id: uuid.UUID,
    # FIX(critical): auth dependencies were missing — added get_tenant_id +
    # get_user_id so unauthenticated callers are rejected at the dependency
    # layer before any DB query runs.
    caller_tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    # FIX(critical): gate on caller's tenant matching the requested tenant so
    # tenant A cannot read tenant B's record.
    if path_tenant_id != caller_tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    result = await db.execute(
        select(tenant_model.Tenant).where(tenant_model.Tenant.id == path_tenant_id)
    )
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return tenant


@router.put("/tenants/{path_tenant_id}", response_model=TenantOut)
async def update_tenant(
    path_tenant_id: uuid.UUID,
    payload: TenantCreate,
    # FIX(critical): auth dependencies were missing.
    caller_tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    # FIX(medium): ownership guard — callers may only update their own tenant.
    if path_tenant_id != caller_tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    stmt = (
        update(tenant_model.Tenant)
        .where(tenant_model.Tenant.id == path_tenant_id)
        .values(name=payload.name, slug=payload.slug)
        .returning(tenant_model.Tenant)
    )
    result = await db.execute(stmt)
    updated = result.fetchone()
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return updated[0]


@router.delete("/tenants/{path_tenant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tenant(
    path_tenant_id: uuid.UUID,
    # FIX(critical): auth dependencies were missing.
    caller_tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    # FIX(critical): ownership guard.
    if path_tenant_id != caller_tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    stmt = (
        delete(tenant_model.Tenant)
        .where(tenant_model.Tenant.id == path_tenant_id)
        .returning(tenant_model.Tenant.id)
    )
    result = await db.execute(stmt)
    # FIX(high): previously returned 204 even when the row didn't exist.
    if result.fetchone() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return None


# ---------------------------------------------------------------------------
# Organization CRUD
# ---------------------------------------------------------------------------

@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    if payload.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tenant ID mismatch.")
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
    result = await db.execute(
        select(org_model.Organization).where(
            org_model.Organization.id == org_id,
            # FIX(high): previously filtered on org_id only — tenant A could
            # read tenant B's organizations. Now scoped to the caller's tenant.
            org_model.Organization.tenant_id == tenant_id,
        )
    )
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found.")
    return org
