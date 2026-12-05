from fastapi import HTTPException
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload
from datetime import datetime, timezone

from app.models import (
    Clinic,
    Product,
    ProductCategory,
    ProductStockMovement,
    User,
)
from app.schemas.products import (
    ProductCreate,
    ProductResponse,
    ProductUpdate,
    ProductStockAdjustment,
)
from app.services.admin_profile_service import get_admin_record

def reject_duplicate_product(
    db,
    clinic_id,
    category_id,
    product_name,
    exclude_product_id=None,
):
    normalized_name = product_name.strip().lower()

    statement = select(Product.product_id).where(
        Product.clinic_id == clinic_id,
        Product.category_id == category_id,
        func.lower(func.trim(Product.product_name)) == normalized_name,
    )

    if exclude_product_id is not None:
        statement = statement.where(
            Product.product_id != exclude_product_id
        )

    existing_id = db.scalar(statement.limit(1))

    if existing_id is not None:
        raise HTTPException(
            409,
            "A product with this name already exists in this category. "
            "Edit the existing product or adjust its stock instead.",
        )

def list_categories(
    db: Session,
    current_user: User,
):
    admin = get_admin_record(db, current_user)

    return db.scalars(
        select(ProductCategory)
        .where(
            or_(
                ProductCategory.clinic_id.is_(None),
                ProductCategory.clinic_id == admin.clinic_id,
            )
        )
        .order_by(
            ProductCategory.category_name,
            ProductCategory.category_id,
        )
    ).all()

def list_clinic_products(
    db: Session,
    current_user: User,
    q: str,
    product_status: str | None,
    category_id: int | None,
    offset: int,
    limit: int,
):
    administrator = get_admin_record(db, current_user)

    statement = (
        select(Product)
        .options(selectinload(Product.category))
        .where(
            Product.clinic_id == administrator.clinic_id,
        )
    )

    keyword = q.strip()

    if keyword:
        statement = statement.where(
            or_(
                Product.product_name.contains(
                    keyword,
                    autoescape=True,
                ),
                Product.description.contains(
                    keyword,
                    autoescape=True,
                ),
            )
        )

    if product_status is not None:
        statement = statement.where(
            Product.status == product_status,
        )

    if category_id is not None:
        statement = statement.where(
            Product.category_id == category_id,
        )

    return db.scalars(
        statement
        .order_by(
            Product.created_at.desc(),
            Product.product_id.desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()


def create_product(
    db: Session,
    current_user: User,
    data: ProductCreate,
):
    try:
        administrator = get_admin_record(db, current_user)

        clinic = db.scalar(
            select(Clinic)
            .where(
                Clinic.clinic_id == administrator.clinic_id,
                Clinic.status == "active",
            )
            .with_for_update()
        )

        if clinic is None:
            raise HTTPException(403, "Your clinic is unavailable.")

        category = db.scalar(
            select(ProductCategory)
            .where(
                ProductCategory.category_id == data.category_id,
                or_(
                    ProductCategory.clinic_id.is_(None),
                    ProductCategory.clinic_id == clinic.clinic_id,
                ),
            )
        )

        if category is None:
            raise HTTPException(
                422,
                "Select a shared category or one belonging "
                "to your clinic.",
            )

        reject_duplicate_product(
            db,
            clinic.clinic_id,
            data.category_id,
            data.product_name,
        )

        product = Product(
            clinic_id=clinic.clinic_id,
            category=category,
            product_name=data.product_name.strip(),
            description=data.description or None,
            price=data.price,
            stock_quantity=data.stock_quantity,
            status=data.status,
            target_species=data.target_species,
            minimum_age_months=data.minimum_age_months,
            suitability_notes=data.suitability_notes or None,
            recommendation_enabled=data.recommendation_enabled,
            recommendation_tags=data.recommendation_tags,
        )

        db.add(product)
        db.flush()

        if product.stock_quantity > 0:
            db.add(
                ProductStockMovement(
                    product_id=product.product_id,
                    created_by_user_id=current_user.user_id,
                    quantity_change=product.stock_quantity,
                    quantity_before=0,
                    quantity_after=product.stock_quantity,
                    reason="Opening stock when product was created.",
                )
            )

        result = ProductResponse.model_validate(product)

        db.commit()
        return result

    except Exception:
        db.rollback()
        raise

def get_product_summary(
    db: Session,
    current_user: User,
):
    administrator = get_admin_record(db, current_user)

    counts = db.execute(
        select(
            func.count(Product.product_id).label("total"),
            func.coalesce(
                func.sum(
                    case(
                        (Product.status == "active", 1),
                        else_=0,
                    )
                ),
                0,
            ).label("active"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Product.status == "active")
                            & (Product.stock_quantity > 0)
                            & (Product.stock_quantity <= 5),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("low_stock"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Product.status == "active")
                            & (Product.stock_quantity == 0),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("out_of_stock"),
        )
        .where(
            Product.clinic_id == administrator.clinic_id,
        )
    ).mappings().one()

    return {
        key: int(value or 0)
        for key, value in counts.items()
    }

def update_product(
    db: Session,
    current_user: User,
    product_id: int,
    data: ProductUpdate,
):
    try:
        administrator = get_admin_record(db, current_user)

        clinic = db.scalar(
            select(Clinic)
            .where(
                Clinic.clinic_id == administrator.clinic_id,
                Clinic.status == "active",
            )
            .with_for_update()
        )

        if clinic is None:
            raise HTTPException(403, "Your clinic is unavailable.")

        product = db.scalar(
            select(Product)
            .where(
                Product.product_id == product_id,
                Product.clinic_id == clinic.clinic_id,
            )
            .options(selectinload(Product.category))
            .execution_options(populate_existing=True)
            .with_for_update()
        )

        if product is None:
            raise HTTPException(404, "Product not found.")

        if product.version != data.expected_version:
            raise HTTPException(
                409,
                "This product changed. Reload the catalogue "
                "and reopen the product before editing.",
            )

        category = db.scalar(
            select(ProductCategory)
            .where(
                ProductCategory.category_id == data.category_id,
                or_(
                    ProductCategory.clinic_id.is_(None),
                    ProductCategory.clinic_id == clinic.clinic_id,
                ),
            )
        )

        if category is None:
            raise HTTPException(
                422,
                "Select a shared category or one belonging "
                "to your clinic.",
            )

        reject_duplicate_product(
            db,
            clinic.clinic_id,
            data.category_id,
            data.product_name,
            exclude_product_id=product.product_id,
        )

        product.category = category
        product.product_name = data.product_name.strip()
        product.description = data.description or None
        product.price = data.price
        product.status = data.status
        for field in (
            "target_species",
            "minimum_age_months",
            "suitability_notes",
            "recommendation_enabled",
            "recommendation_tags",
        ):
            if field in data.model_fields_set:
                setattr(product, field, getattr(data, field))
        product.version += 1
        product.updated_at = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

        db.flush()

        result = ProductResponse.model_validate(product)

        db.commit()
        return result

    except Exception:
        db.rollback()
        raise

def adjust_product_stock(
    db: Session,
    current_user: User,
    product_id: int,
    data: ProductStockAdjustment,
):
    try:
        administrator = get_admin_record(db, current_user)

        clinic = db.scalar(
            select(Clinic)
            .where(
                Clinic.clinic_id == administrator.clinic_id,
                Clinic.status == "active",
            )
            .with_for_update()
        )

        if clinic is None:
            raise HTTPException(403, "Your clinic is unavailable.")

        product = db.scalar(
            select(Product)
            .where(
                Product.product_id == product_id,
                Product.clinic_id == clinic.clinic_id,
            )
            .options(selectinload(Product.category))
            .execution_options(populate_existing=True)
            .with_for_update()
        )

        if product is None:
            raise HTTPException(404, "Product not found.")

        if product.version != data.expected_version:
            raise HTTPException(
                409,
                "This product changed. Reload the catalogue "
                "and reopen the stock adjustment.",
            )

        before = product.stock_quantity
        after = before + data.quantity_change

        if after < 0:
            raise HTTPException(
                422,
                "The adjustment would make stock negative.",
            )

        if after > 1000000:
            raise HTTPException(
                422,
                "Stock cannot exceed 1,000,000 units.",
            )

        product.stock_quantity = after
        product.version += 1
        product.updated_at = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

        db.add(
            ProductStockMovement(
                product_id=product.product_id,
                created_by_user_id=current_user.user_id,
                quantity_change=data.quantity_change,
                quantity_before=before,
                quantity_after=after,
                reason=data.reason,
            )
        )

        db.flush()

        result = ProductResponse.model_validate(product)

        db.commit()
        return result

    except Exception:
        db.rollback()
        raise


def list_product_stock_history(
    db: Session,
    current_user: User,
    product_id: int,
    offset: int,
    limit: int,
):
    administrator = get_admin_record(db, current_user)

    product = db.scalar(
        select(Product.product_id)
        .where(
            Product.product_id == product_id,
            Product.clinic_id == administrator.clinic_id,
        )
    )

    if product is None:
        raise HTTPException(404, "Product not found.")

    return db.scalars(
        select(ProductStockMovement)
        .where(
            ProductStockMovement.product_id == product_id,
        )
        .order_by(
            ProductStockMovement.created_at.desc(),
            ProductStockMovement.movement_id.desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()

def _lock_product_action(db, current_user, product_id, expected_version):
    administrator = get_admin_record(db, current_user)
    clinic = db.scalar(select(Clinic).where(
        Clinic.clinic_id == administrator.clinic_id,
        Clinic.status == "active").with_for_update())
    if clinic is None:
        raise HTTPException(403, "Your clinic is unavailable.")
    product = db.scalar(select(Product).where(
        Product.product_id == product_id,
        Product.clinic_id == clinic.clinic_id)
        .execution_options(populate_existing=True).with_for_update())
    if product is None:
        raise HTTPException(404, "Product not found.")
    if product.version != expected_version:
        raise HTTPException(409, "This product changed. Reload the catalogue before continuing.")
    return product


def change_product_status(db, current_user, product_id, data):
    try:
        product = _lock_product_action(db, current_user, product_id, data.expected_version)
        if data.status == "active" and product.status != "active":
            reject_duplicate_product(db, product.clinic_id, product.category_id,
                                     product.product_name, exclude_product_id=product.product_id)
        if product.status != data.status:
            product.status = data.status
            product.version += 1
            product.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        result = dict(product_id=product.product_id, status=product.status, version=product.version)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def product_has_links(db, product_id):
    # Check every declared FK, including carts and clinical recommendations.
    # No cascade deletion and no removal of history to make a product deletable.
    for table in sorted(Product.metadata.tables.values(), key=lambda table: table.name):
        for column in table.columns:
            if any(fk.target_fullname == "products.product_id" for fk in column.foreign_keys):
                found = db.execute(select(column).where(column == product_id).limit(1)).first()
                if found is not None:
                    return True
    return False


def delete_unused_product(db, current_user, product_id, data):
    from sqlalchemy.exc import IntegrityError
    try:
        product = _lock_product_action(db, current_user, product_id, data.expected_version)
        if product.stock_quantity != 0:
            raise HTTPException(409, "Only products with zero stock can be permanently deleted. Archive this product instead.")
        if product_has_links(db, product_id):
            raise HTTPException(409, "This product has linked records or stock history. Archive it instead.")
        db.delete(product)
        db.flush()
        db.commit()
        return dict(deleted=True, product_id=product_id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This product is in use. Reload the catalogue or archive it instead.") from None
    except Exception:
        db.rollback()
        raise



def stock_history_options(db, current_user):
    administrator = get_admin_record(db, current_user)
    products = db.execute(select(Product.product_id, Product.product_name)
        .where(Product.clinic_id == administrator.clinic_id)
        .order_by(Product.product_name, Product.product_id)).all()
    scope = select(Product.product_id).where(Product.clinic_id == administrator.clinic_id)
    actors = db.execute(select(User.user_id, User.full_name)
        .join(ProductStockMovement, ProductStockMovement.created_by_user_id == User.user_id)
        .where(ProductStockMovement.product_id.in_(scope))
        .distinct().order_by(User.full_name, User.user_id)).all()
    types = list(db.scalars(select(ProductStockMovement.movement_type)
        .where(ProductStockMovement.product_id.in_(scope))
        .distinct().order_by(ProductStockMovement.movement_type)))
    return dict(products=[dict(id=id, name=name) for id,name in products],
                actors=[dict(id=id, name=name) for id,name in actors], movement_types=types)


def stock_history_overview(db, current_user, date_from=None, date_to=None,
                           q='', product_id=None, movement_type=None, actor=None,
                           offset=0, limit=20):
    from app.services.report_service import period
    administrator = get_admin_record(db, current_user)
    start, end, utc_start, utc_end = period(date_from, date_to)
    statement = (select(ProductStockMovement, Product.product_name,
                         ProductCategory.category_name, User.full_name)
        .select_from(ProductStockMovement)
        .join(Product, Product.product_id == ProductStockMovement.product_id)
        .join(ProductCategory, ProductCategory.category_id == Product.category_id)
        .outerjoin(User, User.user_id == ProductStockMovement.created_by_user_id)
        .where(Product.clinic_id == administrator.clinic_id,
               ProductStockMovement.created_at >= utc_start,
               ProductStockMovement.created_at < utc_end))
    if product_id is not None:
        # Prevent another clinic's product identifier from being used as a filter.
        exists = db.scalar(select(Product.product_id).where(
            Product.product_id == product_id, Product.clinic_id == administrator.clinic_id))
        if exists is None:
            raise HTTPException(404, 'Product not found in your clinic.')
        statement = statement.where(ProductStockMovement.product_id == product_id)
    if q and q.strip():
        pattern = '%' + q.strip().replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
        statement = statement.where(Product.product_name.ilike(pattern, escape='!'))
    if movement_type:
        statement = statement.where(ProductStockMovement.movement_type == movement_type)
    if actor == 'system':
        statement = statement.where(ProductStockMovement.created_by_user_id.is_(None))
    elif actor:
        if not actor.isascii() or not actor.isdigit() or not 1 <= int(actor) <= 2147483647:
            raise HTTPException(422, 'Select a valid recorded-by filter.')
        statement = statement.where(ProductStockMovement.created_by_user_id == int(actor))
    filtered = statement.with_only_columns(
        ProductStockMovement.movement_id, ProductStockMovement.quantity_change).subquery()
    totals = db.execute(select(func.count().label('movements'),
        func.coalesce(func.sum(case((filtered.c.quantity_change > 0, filtered.c.quantity_change), else_=0)),0).label('added'),
        func.coalesce(func.sum(case((filtered.c.quantity_change < 0, -filtered.c.quantity_change), else_=0)),0).label('removed'),
        func.coalesce(func.sum(filtered.c.quantity_change),0).label('net'))).one()
    records = db.execute(statement.order_by(ProductStockMovement.created_at.desc(),
        ProductStockMovement.movement_id.desc()).offset(offset).limit(limit+1)).all()
    items = []
    for movement, name, category, full_name in records[:limit]:
        created = movement.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        items.append(dict(movement_id=movement.movement_id, product_id=movement.product_id,
            product_name=name, category_name=category, created_at=created,
            movement_type=movement.movement_type, quantity_change=movement.quantity_change,
            quantity_before=movement.quantity_before, quantity_after=movement.quantity_after,
            reason=movement.reason, created_by_user_id=movement.created_by_user_id,
            actor_name=full_name or ('System' if movement.created_by_user_id is None else 'Unavailable user'),
            reference_order_id=movement.reference_order_id))
    return dict(date_from=start,date_to=end,items=items,total=int(totals.movements),
                offset=offset,limit=limit,has_more=len(records)>limit,
                summary=dict(movements=int(totals.movements),units_added=int(totals.added),
                             units_removed=int(totals.removed),net_change=int(totals.net)))
