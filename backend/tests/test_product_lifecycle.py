import unittest
from decimal import Decimal
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models import (User,Clinic,ClinicAdministrator,ProductCategory,Product,
    CartItem,OrderItem,ProductStockMovement,ConsultationProductRecommendation)
from app.schemas.products import ProductStatusUpdate,ProductVersionRequest
from app.services import product_service as service


class ProductLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        # Only the tables used by this service, not unrelated MySQL-only constraints.
        for model in [User,Clinic,ClinicAdministrator,ProductCategory,Product,
                      CartItem,OrderItem,ProductStockMovement,ConsultationProductRecommendation]:
            model.__table__.create(self.engine)
        self.db=Session(self.engine)
        self.user=User(user_id=1,full_name='Admin',email='admin@example.com',password_hash='unused',role='clinic_administrator',status='active')
        self.db.add_all([self.user,Clinic(clinic_id=1,clinic_code='C1',clinic_name='Clinic One',status='active'),
            Clinic(clinic_id=2,clinic_code='C2',clinic_name='Clinic Two',status='active'),
            ProductCategory(category_id=1,category_name='Brushing',clinic_id=None)])
        self.db.flush()
        self.db.add(ClinicAdministrator(user_id=1,clinic_id=1,clinic_name='Clinic One',membership_status='approved'))
        self.product=Product(product_id=1,clinic_id=1,category_id=1,product_name='Unused Brush',
            price=Decimal('10'),stock_quantity=0,status='active',version=1,
            recommendation_enabled=1,recommendation_tags=['routine_oral_hygiene'])
        self.db.add(self.product);self.db.commit()

    def tearDown(self):self.db.close();self.engine.dispose()

    def delete(self, version=1):
        return service.delete_unused_product(self.db,self.user,1,ProductVersionRequest(expected_version=version))

    def test_unused_zero_stock_product_can_be_deleted(self):
        self.assertTrue(self.delete()['deleted'])
        self.assertIsNone(self.db.get(Product,1))

    def test_nonzero_stock_cannot_be_deleted(self):
        self.product.stock_quantity=5;self.db.commit()
        with self.assertRaises(HTTPException) as result:self.delete()
        self.assertEqual(result.exception.status_code,409)
        self.assertEqual(self.db.get(Product,1).stock_quantity,5)

    def test_cart_reference_blocks_deletion(self):
        self.db.add(CartItem(cart_id=1,product_id=1,quantity=1,unit_price=10));self.db.commit()
        with self.assertRaises(HTTPException):self.delete()
        self.assertIsNotNone(self.db.get(Product,1))

    def test_order_reference_blocks_deletion(self):
        self.db.add(OrderItem(order_id=1,product_id=1,quantity=1,unit_price=10,subtotal=10));self.db.commit()
        with self.assertRaises(HTTPException):self.delete()
        self.assertIsNotNone(self.db.get(Product,1))

    def test_stock_history_blocks_deletion_even_after_stock_returns_to_zero(self):
        self.db.add_all([ProductStockMovement(product_id=1,quantity_change=1,quantity_before=0,quantity_after=1,reason='Opening stock'),
            ProductStockMovement(product_id=1,quantity_change=-1,quantity_before=1,quantity_after=0,reason='Damaged stock')])
        self.db.commit()
        with self.assertRaises(HTTPException):self.delete()
        self.assertIsNotNone(self.db.get(Product,1))

    def test_clinical_recommendation_blocks_deletion(self):
        self.db.add(ConsultationProductRecommendation(consultation_id=1,product_id=1,product_name_snapshot='Unused Brush'));self.db.commit()
        with self.assertRaises(HTTPException):self.delete()

    def test_archive_restore_preserves_stock_price_tags_and_history(self):
        self.db.add(OrderItem(order_id=1,product_id=1,quantity=1,unit_price=10,subtotal=10));self.db.commit()
        result=service.change_product_status(self.db,self.user,1,ProductStatusUpdate(expected_version=1,status='inactive'))
        self.assertEqual(result['status'],'inactive')
        self.assertEqual(self.product.price,Decimal('10'))
        self.assertEqual(self.product.recommendation_tags,['routine_oral_hygiene'])
        result=service.change_product_status(self.db,self.user,1,ProductStatusUpdate(expected_version=2,status='active'))
        self.assertEqual(result['status'],'active')
        self.assertEqual(self.db.query(OrderItem).count(),1)

    def test_other_clinic_is_not_accessible(self):
        self.product.clinic_id=2;self.db.commit()
        with self.assertRaises(HTTPException) as result:self.delete()
        self.assertEqual(result.exception.status_code,404)
        with self.assertRaises(HTTPException):
            service.change_product_status(self.db,self.user,1,ProductStatusUpdate(expected_version=1,status='inactive'))

    def test_non_admin_cannot_delete(self):
        self.user.role='pet_owner';self.db.commit()
        with self.assertRaises(HTTPException) as result:self.delete()
        self.assertEqual(result.exception.status_code,403)

    def test_stale_version_cannot_delete_or_archive(self):
        with self.assertRaises(HTTPException):self.delete(99)
        with self.assertRaises(HTTPException):
            service.change_product_status(self.db,self.user,1,ProductStatusUpdate(expected_version=99,status='inactive'))
        self.assertEqual(self.db.get(Product,1).status,'active')

    def test_duplicate_restore_is_blocked(self):
        self.product.status='inactive'
        self.db.add(Product(clinic_id=1,category_id=1,product_name='unused brush',price=10,stock_quantity=0,status='active'))
        self.db.commit()
        with self.assertRaises(HTTPException):
            service.change_product_status(self.db,self.user,1,ProductStatusUpdate(expected_version=1,status='active'))
        self.assertEqual(self.db.get(Product,1).status,'inactive')


if __name__=='__main__':unittest.main()
