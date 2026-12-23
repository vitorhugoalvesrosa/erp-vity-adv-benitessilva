from django.urls import path

from . import avisos_views, inbox_views

urlpatterns = [
    path("whatsapp/", inbox_views.inbox, name="whatsapp-inbox"),
    path("whatsapp/lista/", inbox_views.lista, name="whatsapp-lista"),
    path("whatsapp/nova/", inbox_views.nova, name="whatsapp-nova"),
    path("whatsapp/avisos/", avisos_views.avisos, name="whatsapp-avisos"),
    path("whatsapp/<int:pk>/", inbox_views.inbox, name="whatsapp-conversa"),
    path("whatsapp/<int:pk>/atualizacoes/", inbox_views.atualizacoes, name="whatsapp-atualizacoes"),
    path("whatsapp/<int:pk>/enviar/", inbox_views.enviar, name="whatsapp-enviar"),
    path("whatsapp/<int:pk>/modelo/", inbox_views.modelo, name="whatsapp-modelo"),
    path("whatsapp/<int:pk>/acao/", inbox_views.acao, name="whatsapp-acao"),
    path("whatsapp/<int:pk>/exportar/", inbox_views.exportar, name="whatsapp-exportar"),
    path("whatsapp/<int:pk>/ligar/", inbox_views.ligacao_iniciar, name="whatsapp-ligar"),
    path("whatsapp/<int:pk>/registrar-ligacao/", inbox_views.ligacao_registrar, name="whatsapp-ligacao-registrar"),
    path("whatsapp/midia/<int:pk>/", inbox_views.midia, name="whatsapp-midia"),
    path("whatsapp/ligacoes/tocando/", inbox_views.ligacoes_tocando, name="whatsapp-ligacoes-tocando"),
    path("whatsapp/ligacoes/<int:pk>/", inbox_views.ligacao_estado, name="whatsapp-ligacao-estado"),
    path("whatsapp/ligacoes/<int:pk>/atender/", inbox_views.ligacao_atender, name="whatsapp-ligacao-atender"),
    path("whatsapp/ligacoes/<int:pk>/recusar/", inbox_views.ligacao_recusar, name="whatsapp-ligacao-recusar"),
    path("whatsapp/ligacoes/<int:pk>/encerrar/", inbox_views.ligacao_encerrar, name="whatsapp-ligacao-encerrar"),
    path("whatsapp/ligacoes/<int:pk>/anotar/", inbox_views.ligacao_anotar, name="whatsapp-ligacao-anotar"),
    path("administracao/whatsapp/", inbox_views.configuracao, name="whatsapp-settings"),
    path("administracao/whatsapp/avisos/", avisos_views.configuracao, name="whatsapp-avisos-config"),
    path("administracao/whatsapp/remover/", inbox_views.configuracao_remover, name="whatsapp-settings-remove"),
    path("administracao/whatsapp/qrcode/status/", inbox_views.qrcode_status, name="whatsapp-qrcode-status"),
]
