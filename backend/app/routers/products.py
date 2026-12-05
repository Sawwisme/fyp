from datetime import date
from typing import Literal
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Path,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_roles
from app.models import User
from app.schemas.products import (
    ProductVersionRequest,
    ProductStatusUpdate,
    ProductCategoryResponse,
    ProductCreate,
    ProductResponse,
    ProductUpdate,
    ProductStockAdjustment,
    ProductStockMovementResponse,
    ProductCategoryCreate,
)
from app.services import product_service, product_image_service, product_category_service


router = APIRouter(
    prefix="/clinic-products",
    tags=["Clinic Products"],
)


@router.get(
    "/categories",
    response_model=list[ProductCategoryResponse],
)
def list_categories(
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.list_categories(
        db,
        current_user,
    )

@router.post(
    "/categories",
    response_model=ProductCategoryResponse,
)
def create_category(
    data: ProductCategoryCreate,
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_category_service.create_category(
        db,
        current_user,
        data,
    )


@router.get(
    "",
    response_model=list[ProductResponse],
)
def list_products(
    q: str = Query(default="", max_length=100),
    product_status: Literal["active", "inactive"] | None = None,
    category_id: int | None = Query(
        default=None,
        ge=1,
        le=2147483647,
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.list_clinic_products(
        db,
        current_user,
        q,
        product_status,
        category_id,
        offset,
        limit,
    )


@router.post(
    "",
    response_model=ProductResponse,
    status_code=201,
)
def create_product(
    data: ProductCreate,
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.create_product(
        db,
        current_user,
        data,
    )

@router.get(
    "/summary",
    response_model=dict[str, int],
)
def get_product_summary(
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.get_product_summary(
        db,
        current_user,
    )

@router.get('/stock-history/options')
def stock_history_options(
    current_user: User = Depends(require_roles('clinic_administrator')),
    db: Session = Depends(get_db),
):
    return product_service.stock_history_options(db, current_user)


@router.get('/stock-history')
def stock_history_overview(
    date_from: date | None = None,
    date_to: date | None = None,
    q: str = Query(default='', max_length=100),
    product_id: int | None = Query(default=None, ge=1, le=2147483647),
    movement_type: str | None = Query(default=None, max_length=30),
    actor: str | None = Query(default=None, max_length=20),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(require_roles('clinic_administrator')),
    db: Session = Depends(get_db),
):
    return product_service.stock_history_overview(
        db,current_user,date_from,date_to,q,product_id,movement_type,actor,offset,limit)


@router.put(
    "/{product_id}",
    response_model=ProductResponse,
)
def update_product(
    data: ProductUpdate,
    product_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.update_product(
        db,
        current_user,
        product_id,
        data,
    )

@router.post(
    "/{product_id}/stock-adjustments",
    response_model=ProductResponse,
    status_code=201,
)
def adjust_product_stock(
    data: ProductStockAdjustment,
    product_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.adjust_product_stock(
        db,
        current_user,
        product_id,
        data,
    )


@router.get(
    "/{product_id}/stock-history",
    response_model=list[ProductStockMovementResponse],
)
def list_product_stock_history(
    product_id: int = Path(ge=1, le=2147483647),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_service.list_product_stock_history(
        db,
        current_user,
        product_id,
        offset,
        limit,
    )

@router.post(
    "/{product_id}/image",
    response_model=ProductResponse,
)
def upload_product_image(
    product_id: int = Path(ge=1, le=2147483647),
    expected_version: int = Form(ge=1, le=2147483647),
    file: UploadFile = File(...),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    try:
        return product_image_service.upload_product_image(
            db,
            current_user,
            product_id,
            expected_version,
            file,
        )
    finally:
        file.file.close()


@router.get("/images/{filename}")
def get_product_image(
    filename: str = Path(
        pattern=r"^[a-f0-9]{32}\.jpg$",
    ),
):
    target = product_image_service.get_product_image_path(
        filename
    )

    return FileResponse(
        path=target,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )

@router.patch(
    "/categories/{category_id}",
    response_model=ProductCategoryResponse,
)
def edit_category(
    data: ProductCategoryCreate,
    category_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_category_service.manage_category(
        db, current_user, category_id, data
    )


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(
        require_roles("clinic_administrator")
    ),
    db: Session = Depends(get_db),
):
    return product_category_service.manage_category(
        db, current_user, category_id
    )

@router.patch("/{product_id}/status")
def change_product_status(
    data: ProductStatusUpdate,
    product_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(require_roles("clinic_administrator")),
    db: Session = Depends(get_db),
):
    return product_service.change_product_status(db, current_user, product_id, data)


@router.delete("/{product_id}")
def delete_unused_product(
    data: ProductVersionRequest,
    product_id: int = Path(ge=1, le=2147483647),
    current_user: User = Depends(require_roles("clinic_administrator")),
    db: Session = Depends(get_db),
):
    return product_service.delete_unused_product(db, current_user, product_id, data)


