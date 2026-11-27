from django.urls import path

from . import views_admin as adm, views_auth as au, views_media as me, views_share as sh

urlpatterns = [
    path("api/auth/me", au.me),
    path("api/auth/login", au.login_view),
    path("api/auth/logout", au.logout_view),
    path("api/auth/password", au.change_password),
    path("api/auth/reset", au.reset_request),
    path("api/auth/reset/confirm", au.reset_confirm),

    path("api/media", me.media_list),
    path("api/albums/search", me.album_search),
    path("api/media/<int:mid>", me.media_detail),
    path("api/timeline", me.timeline),
    path("api/map/clusters", me.map_clusters),
    path("api/albums", me.album_create),
    path("api/albums/<str:aid>", me.album_view),
    path("api/albums/<int:aid>/update", me.album_update),
    path("api/albums/<int:aid>/scan", me.album_scan),
    path("api/albums/<int:aid>/cover", me.album_cover),
    path("api/albums/<int:aid>/zip", me.album_zip),
    path("api/albums/<int:aid>/upload", me.upload),
    path("api/geocode", adm.geocode_search),

    path("api/shares", sh.shares),
    path("api/shares/<int:sid>", sh.share_detail),
    path("api/shares/<int:sid>/media", sh.share_media_edit),
    path("api/s/<str:token>", sh.share_public),
    path("api/s/<str:token>/unlock", sh.share_unlock),
    path("api/s/<str:token>/items", sh.share_items),

    path("api/admin/status", adm.status),
    path("api/admin/scan", adm.scan),
    path("api/admin/jobs/<int:jid>/cancel", adm.job_cancel),
    path("api/admin/issues", adm.issues),
    path("api/admin/users", adm.users),
    path("api/admin/users/<int:uid>", adm.user_update),
    path("api/admin/settings", adm.app_settings),
    path("api/places", adm.places_review),
    path("api/places/<int:pid>", adm.place_resolve),

    path("f/s/<str:token>/zip", sh.share_zip),
    path("f/s/<str:token>/<str:variant>/<int:mid>", sh.share_file),
    path("f/<str:variant>/<int:mid>", me.file_view),
]
