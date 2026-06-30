from unittest.mock import patch

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase


class StockApiTests(APITestCase):
    @patch("stocks.views.get_stock_history")
    def test_history_endpoint(self, mock_history):
        mock_history.return_value = [{"date": "2025-01-01", "close": 1234.0}]
        response = self.client.get(
            reverse("stock-history", kwargs={"symbol": "INFY.NS"}),
            {"period": "3mo"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["close"], 1234.0)
        mock_history.assert_called_once_with("INFY.NS", "3mo")

    def test_analysis_requires_symbol(self):
        response = self.client.post(reverse("analyze-stock"), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("stocks.views.analyze_stock")
    def test_analysis_endpoint(self, mock_analysis):
        mock_analysis.return_value = {
            "strengths": ["Strong trend"],
            "risks": ["Valuation"],
            "investment_outlook": "Balanced",
            "sentiment": "Neutral",
        }
        response = self.client.post(
            reverse("analyze-stock"), {"symbol": "INFY.NS"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["sentiment"], "Neutral")
