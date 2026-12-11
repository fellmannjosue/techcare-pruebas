# <--- hecho por claude code (11-dic-2026): monitoreo de equipos (.exe)
from django.urls import path

from . import views

app_name = 'equipos'

urlpatterns = [
    path('', views.lista, name='lista'),
    path('excel/', views.exportar_excel, name='excel'),
    path('<int:pk>/', views.detalle, name='detalle'),
    path('api/latido/', views.latido, name='latido'),
]
