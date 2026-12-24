from django.urls import path
from . import views

urlpatterns = [

    path('lobby/', views.lobby_view, name='match_lobby'),
    path('<int:match_id>/', views.match_view, name='match_view'),

    path('api/create/', views.create_match, name='create_match'),
    path('api/<int:match_id>/join/', views.join_match, name='join_match'),
    path('api/<int:match_id>/leave/', views.leave_match, name='leave_match'),
    path('api/<int:match_id>/rematch/', views.create_rematch, name='create_rematch'),
    path('api/<int:match_id>/state/', views.match_state, name='match_state'),
    path('api/lobby/data/', views.lobby_data, name='lobby_data'),
    path('api/open-play/', views.open_play, name='open_play'),
    path('api/open-play/<int:match_id>/cancel/', views.cancel_open_play, name='cancel_open_play'),

    path('api/queue/join/', views.queue_join, name='queue_join'),
    path('api/queue/leave/', views.queue_leave, name='queue_leave'),
    path('api/queue/status/', views.queue_status, name='queue_status'),
    path('api/<int:match_id>/pgn/', views.match_pgn, name='match_pgn'),
    path('api/challenge/<str:username>/', views.send_challenge, name='send_challenge'),
    path('api/challenge/<int:challenge_id>/accept/', views.accept_challenge, name='accept_challenge'),
    path('api/challenge/<int:challenge_id>/decline/', views.decline_challenge, name='decline_challenge'),
    path('api/challenge/<int:challenge_id>/cancel/', views.cancel_challenge, name='cancel_challenge'),
    path('api/challenges/status/', views.challenge_status, name='challenge_status'),
    path('api/challenges/', views.list_challenges, name='list_challenges'),
]
