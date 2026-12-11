# <--- hecho por claude code (11-dic-2026): bitácora de lecturas a SQL Server
from django.urls import path

from . import views

app_name = 'lecturas_sql'

urlpatterns = [
    path('', views.lista, name='lista'),
    path('excel/', views.exportar_excel, name='excel'),
    path('reglas/', views.reglas_guardar, name='reglas'),
    path('alerta/<int:pk>/revisada/', views.alerta_revisada, name='alerta_revisada'),
]
