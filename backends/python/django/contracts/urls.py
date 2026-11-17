from django.urls import path
from . import views

urlpatterns = [
    path("api/contracts/cards", views.cards, name="contracts-cards"),
    path("api/contracts/cards/<int:item_id>", views.card, name="contracts-card"),
    path("api/contracts/cards/<int:item_id>/customer", views.customer_details, name="contracts-customer"),
    path(
        "api/contracts/cards/<int:item_id>/assets/<str:asset_id>",
        views.asset,
        name="contracts-asset",
    ),
    path("api/contracts/cards/<int:item_id>/generate", views.generate, name="contracts-generate"),
]
