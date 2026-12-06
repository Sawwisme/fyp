import unittest


class ApplicationImportTests(unittest.TestCase):
    def test_full_app_imports_and_registers_pet_lifecycle_routes(self):
        # Import every registered router without starting background workers.
        from app.main import app

        paths = app.openapi()["paths"]
        self.assertIn("patch", paths["/pets/{pet_id}/archive"])
        self.assertIn("delete", paths["/pets/{pet_id}"])
