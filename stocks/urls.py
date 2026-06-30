from django.urls import path
from .views import (
    StockListView, StockView, StockHistoryView, AnalyzeStockView, StockChatView
)

urlpatterns = [
    path("", StockListView.as_view(), name="stock-list"),
    path("chat/", StockChatView.as_view(), name="stock-chat"),
    path("analyze/", AnalyzeStockView.as_view(), name="analyze-stock"),
    path("<str:symbol>/", StockView.as_view(), name="stock-detail"),
    path("history/<str:symbol>/", StockHistoryView.as_view(), name="stock-history"),
]