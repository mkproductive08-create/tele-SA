import unittest
from engine import profit_loss

class TestEngine(unittest.TestCase):

    def test_profit_loss_empty(self):
        transactions = []
        result = profit_loss(transactions)

        self.assertEqual(result["income"], 0.0)
        self.assertEqual(result["expense"], 0.0)
        self.assertEqual(result["net"], 0.0)
        self.assertEqual(result["pending_in"], 0.0)
        self.assertEqual(result["pending_out"], 0.0)
        self.assertEqual(result["breakdown"], {})
        self.assertEqual(result["count"], 0)

    def test_profit_loss_basic(self):
        transactions = [
            {"amount": 100.0, "type": "income", "category": "sales", "status": "settled"},
            {"amount": 50.0, "type": "expense", "category": "supplies", "status": "settled"},
        ]
        result = profit_loss(transactions)

        self.assertEqual(result["income"], 100.0)
        self.assertEqual(result["expense"], 50.0)
        self.assertEqual(result["net"], 50.0)
        self.assertEqual(result["pending_in"], 0.0)
        self.assertEqual(result["pending_out"], 0.0)
        self.assertEqual(result["breakdown"], {"income:sales": 100.0, "expense:supplies": 50.0})
        self.assertEqual(result["count"], 2)

    def test_profit_loss_pending(self):
        transactions = [
            {"amount": 100.0, "type": "income", "category": "sales", "status": "pending"},
            {"amount": 50.0, "type": "expense", "category": "supplies", "status": "pending"},
        ]
        result = profit_loss(transactions)

        self.assertEqual(result["income"], 0.0)
        self.assertEqual(result["expense"], 0.0)
        self.assertEqual(result["net"], 0.0)
        self.assertEqual(result["pending_in"], 100.0)
        self.assertEqual(result["pending_out"], 50.0)
        self.assertEqual(result["breakdown"], {})
        self.assertEqual(result["count"], 2)

    def test_profit_loss_complex(self):
        transactions = [
            {"amount": 100.123, "type": "income", "category": "sales", "status": "settled"},
            {"amount": 50.456, "type": "income", "category": "sales", "status": "settled"},
            {"amount": 200.0, "type": "expense", "category": "rent", "status": "settled"},
            {"amount": 30.0, "type": "expense", "category": "supplies", "status": "settled"},
            {"amount": 500.0, "type": "income", "category": "sales", "status": "pending"},
            {"amount": 150.0, "type": "expense", "category": "supplies", "status": "pending"},
        ]
        result = profit_loss(transactions)

        # 100.123 + 50.456 = 150.579 -> round to 150.58
        self.assertEqual(result["income"], 150.58)
        self.assertEqual(result["expense"], 230.0)
        self.assertEqual(result["net"], round(150.58 - 230.0, 2))
        self.assertEqual(result["pending_in"], 500.0)
        self.assertEqual(result["pending_out"], 150.0)
        self.assertEqual(result["breakdown"], {
            "income:sales": 150.58,
            "expense:rent": 200.0,
            "expense:supplies": 30.0
        })
        self.assertEqual(result["count"], 6)

if __name__ == '__main__':
    unittest.main()
