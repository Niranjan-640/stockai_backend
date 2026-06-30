import json
import os
import time
import logging

from google import genai

from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Stock
from .services import (
    StockDataError,
    analyze_stock,
    get_active_stocks,
    get_multiple_stocks,
    get_stock_data,
    get_stock_history,
)

logger = logging.getLogger(__name__)


def find_stocks_in_message(message):
    message = message.upper()

    matched_stocks = []

    stocks = Stock.objects.filter(is_active=True)

    for stock in stocks:
        # Match on the symbol (e.g., "TCS")
        symbol_without_suffix = stock.symbol.replace(".NS", "")
        if f" {symbol_without_suffix} " in f" {message} " or message.endswith(f" {symbol_without_suffix}") or message.startswith(f"{symbol_without_suffix} "):
            matched_stocks.append(stock)
            continue
        
        # Match on the full company name
        company_name = stock.company_name.upper()
        if company_name in message:
            matched_stocks.append(stock)
            continue

        # Match on significant words in the company name
        company_words = company_name.replace("LTD", "").replace("LIMITED", "").replace("&", " ").split()
        for word in company_words:
            # Avoid common words, require some length, and check for whole word match
            if len(word) > 3 and word not in ["BANK", "INDIA"] and f" {word} " in f" {message} ":
                matched_stocks.append(stock)
                break

    return matched_stocks


def _generate_gemini_content_with_retry(client, prompt):
    """Calls Gemini API with retry logic for server errors."""
    retries = 3
    delay = 2  # seconds
    for attempt in range(retries):
        try:
            # Suggest using a newer, more stable model if possible.
            model_name = os.environ.get("GEMINI_MODEL", "gemini-1.5-flash")
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            return response
        except Exception as exc:
            # Use "ServerError" from the exception string to avoid direct import dependency
            if "ServerError" in str(type(exc)) and attempt < retries - 1:
                logger.warning(
                    "Gemini server error, attempt %d/%d. Retrying in %d seconds...",
                    attempt + 1, retries, delay
                )
                time.sleep(delay)
    logger.error("Gemini chat failed after all retries.", exc_info=True)
    return None # Return None if all retries fail

class StockChatView(APIView):
    def post(self, request):
        message = request.data.get("message", "").strip()

        if not message:
            return Response(
                {"error": "Message is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            api_key = os.environ.get("GEMINI_API_KEY")
            if not api_key:
                raise StockDataError("GEMINI_API_KEY is not configured on the server.")
            client = genai.Client(api_key=api_key)

            detected_stocks = find_stocks_in_message(message)
            logger.info("Detected stocks for message '%s': %s", message, [s.symbol for s in detected_stocks])

            is_comparison_intent = (
                "COMPARE" in message.upper()
                or " VS " in message.upper()
            )

            if is_comparison_intent and len(detected_stocks) >= 2:
                stock1 = detected_stocks[0]
                stock2 = detected_stocks[1]

                stock1_data = get_stock_data(stock1.symbol)
                stock2_data = get_stock_data(stock2.symbol)

                prompt = f"""
Compare these two stocks.

Stock 1:
{json.dumps(stock1_data, indent=2)}

Stock 2:
{json.dumps(stock2_data, indent=2)}

Compare:
- Market Cap
- PE Ratio
- Current Price
- Strengths
- Risks
- Long-term outlook

Give a final verdict.

Educational information only.
"""

                response = _generate_gemini_content_with_retry(client, prompt)

                answer = response.text if response else \
                    "⚠️ AI service is currently busy. Please try again in a minute."

                return Response(
                    {
                        "answer": answer,
                        "comparison": True,
                        "stocks": [
                            stock1.symbol,
                            stock2.symbol,
                        ],
                    }
                )

            # --- General Question & Analysis Logic ---
            stock_context = ""
            if detected_stocks:
                stock_data_list = []
                try:
                    # Fetch data for all detected stocks to provide context
                    for stock in detected_stocks:
                        stock_data_list.append(get_stock_data(stock.symbol))
                
                except StockDataError as exc:
                    logger.warning("Could not fetch some stock data for chat context: %s", exc)
                    # Continue with any data that was fetched
                
                if stock_data_list:
                    stock_context = f"Context - Live Stock Data:\n{json.dumps(stock_data_list, indent=2)}\n"

            prompt = f"""
You are an AI Stock Market Assistant.

You must only answer questions related to stocks, investing, finance, and market concepts.
If the user asks about anything else, politely decline.

{stock_context}
User Question:
{message}

Use the provided live stock data to answer the question.
This is for educational purposes only, not financial advice.
"""

            response = _generate_gemini_content_with_retry(client, prompt)

            answer = response.text if response else \
                "⚠️ AI service is currently busy. Please try again in a minute."

            return Response(
                {
                    "answer": answer,
                    "stocks_detected": [s.symbol for s in detected_stocks],
                    "comparison": False,
                }
            )
        
        except StockDataError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        
        except Exception as exc:
            logger.exception("An unexpected error occurred in StockChatView: %s", exc)
            return Response(
                {"error": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

class StockPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class StockView(APIView):
    def get(self, request, symbol):
        try:
            return Response(get_stock_data(symbol))
        except StockDataError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_404_NOT_FOUND,
            )


class StockListView(APIView):
    """
    Return an array for legacy clients;
    paginate when page parameters are supplied.
    """

    def get(self, request):
        queryset = get_active_stocks()

        if (
            "page" in request.query_params
            or "page_size" in request.query_params
        ):
            paginator = StockPagination()

            page = paginator.paginate_queryset(
                queryset,
                request,
                view=self,
            )

            return paginator.get_paginated_response(
                get_multiple_stocks(page)
            )

        return Response(get_multiple_stocks(queryset))


class StockHistoryView(APIView):
    def get(self, request, symbol):
        try:
            data = get_stock_history(
                symbol,
                request.query_params.get("period", "1mo"),
            )

            return Response(data)

        except StockDataError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )


class AnalyzeStockView(APIView):
    def post(self, request):
        symbol = str(
            request.data.get("symbol", "")
        ).strip()

        if not symbol:
            return Response(
                {"detail": "symbol is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            return Response(analyze_stock(symbol))

        except StockDataError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
           
