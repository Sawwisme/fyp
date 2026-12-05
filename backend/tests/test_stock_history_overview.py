import unittest
from datetime import date,datetime,timedelta
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models import User,Clinic,ClinicAdministrator,ProductCategory,Product,ProductStockMovement
from app.services import product_service as service


class StockHistoryOverviewTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        for model in [User,Clinic,ClinicAdministrator,ProductCategory,Product,ProductStockMovement]:
            model.__table__.create(self.engine)
        self.db=Session(self.engine)
        self.admin=User(user_id=1,full_name='Clinic Admin',email='a@example.com',password_hash='unused',role='clinic_administrator',status='active')
        self.db.add_all([self.admin,
            User(user_id=2,full_name='Past Staff',email='b@example.com',password_hash='unused',role='veterinarian',status='inactive'),
            User(user_id=3,full_name='Other Clinic Staff',email='c@example.com',password_hash='unused',role='clinic_administrator',status='active'),
            Clinic(clinic_id=1,clinic_code='C1',clinic_name='Clinic One',status='active'),
            Clinic(clinic_id=2,clinic_code='C2',clinic_name='Clinic Two',status='active'),
            ProductCategory(category_id=1,category_name='Brushing',clinic_id=None)])
        self.db.flush()
        self.db.add(ClinicAdministrator(user_id=1,clinic_id=1,clinic_name='Clinic One',membership_status='approved'))
        self.db.add_all([Product(product_id=1,clinic_id=1,category_id=1,product_name='Brush% Special',stock_quantity=10,price=10,status='inactive'),
            Product(product_id=2,clinic_id=2,category_id=1,product_name='Other Clinic Brush',stock_quantity=99,price=10,status='active'),
            Product(product_id=3,clinic_id=1,category_id=1,product_name='Unused Brush',stock_quantity=0,price=10,status='active')])
        self.db.flush()
        values=[(1,1,1,0,1,datetime(2026,12,4,15,59),1,'adjustment',None),
                (2,1,10,1,11,datetime(2026,12,4,16),1,'adjustment',None),
                (3,1,-2,11,9,datetime(2026,12,5,15,59),None,'order_reserved',50),
                (4,1,1,9,10,datetime(2026,12,5,16),2,'adjustment',None),
                (5,2,99,0,99,datetime(2026,12,5,12),3,'adjustment',None)]
        for mid,pid,change,before,after,created,actor,kind,order in values:
            self.db.add(ProductStockMovement(movement_id=mid,product_id=pid,quantity_change=change,
                quantity_before=before,quantity_after=after,created_at=created,created_by_user_id=actor,
                movement_type=kind,reference_order_id=order,reason='Recorded stock movement'))
        self.db.commit()

    def tearDown(self):self.db.close();self.engine.dispose()

    def overview(self,**kwargs):
        return service.stock_history_overview(self.db,self.admin,date(2026,12,5),date(2026,12,5),**kwargs)

    def test_clinic_scope_and_malaysia_date_boundaries(self):
        result=self.overview()
        self.assertEqual([r['movement_id'] for r in result['items']],[3,2])
        self.assertEqual(result['total'],2)
        self.assertEqual(result['items'][0]['created_at'].utcoffset(),timedelta(0))

    def test_summary_uses_all_filtered_movements_not_one_page(self):
        result=self.overview(limit=1)
        self.assertEqual(result['summary'],dict(movements=2,units_added=10,units_removed=2,net_change=8))
        self.assertTrue(result['has_more'])

    def test_stable_pagination(self):
        first=self.overview(limit=1)
        second=self.overview(offset=1,limit=1)
        self.assertEqual(first['items'][0]['movement_id'],3)
        self.assertEqual(second['items'][0]['movement_id'],2)
        self.assertFalse(second['has_more'])

    def test_archived_product_history_remains_visible(self):
        result=self.overview(product_id=1)
        self.assertEqual(result['total'],2)
        self.assertEqual(result['items'][0]['product_name'],'Brush% Special')

    def test_product_filter_cannot_target_another_clinic(self):
        with self.assertRaises(HTTPException) as result:self.overview(product_id=2)
        self.assertEqual(result.exception.status_code,404)

    def test_system_actor_filter(self):
        result=self.overview(actor='system')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['actor_name'],'System')
        self.assertEqual(result['items'][0]['reference_order_id'],50)

    def test_staff_actor_filter(self):
        result=self.overview(actor='1')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['actor_name'],'Clinic Admin')

    def test_invalid_actor_rejected(self):
        with self.assertRaises(HTTPException):self.overview(actor='not-a-user')

    def test_type_and_literal_search_filters(self):
        self.assertEqual(self.overview(movement_type='order_reserved')['total'],1)
        self.assertEqual(self.overview(q='%')['total'],2)
        self.assertEqual(self.overview(q='_')['total'],0)
        self.assertEqual(self.overview(q='Other Clinic')['total'],0)

    def test_options_are_scoped_and_include_past_staff(self):
        result=service.stock_history_options(self.db,self.admin)
        self.assertEqual({p['id'] for p in result['products']},{1,3})
        self.assertEqual({p['id'] for p in result['actors']},{1,2})
        self.assertEqual(set(result['movement_types']),{'adjustment','order_reserved'})

    def test_empty_history_has_zero_totals(self):
        result=self.overview(product_id=3)
        self.assertEqual(result['items'],[])
        self.assertEqual(result['summary']['movements'],0)
        self.assertFalse(result['has_more'])

    def test_non_admin_cannot_read_history(self):
        self.admin.role='pet_owner'
        with self.assertRaises(HTTPException) as result:self.overview()
        self.assertEqual(result.exception.status_code,403)

    def test_read_does_not_change_records(self):
        self.overview()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ProductStockMovement)),5)
        self.assertEqual(self.db.get(Product,1).stock_quantity,10)


if __name__=='__main__':unittest.main()
