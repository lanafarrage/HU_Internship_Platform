from django.urls import path
from django.views.generic import RedirectView
from . import views

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="accounts:site_home")),
    path('browse/', views.browse_internships, name='browse_internships'),
    path('apply/<uuid:public_id>/', views.apply_internship, name='apply_internship'),
    path('recommended/', views.recommended_internships, name='recommended_internships'),
    path('my-applications/', views.my_applications, name='my_applications'),  
    path('profile/cv/', views.profile_cv, name='profile_cv'),
    path('profile/', views.student_profile, name='student_profile'),
    path('applications/<int:pk>/withdraw/', views.withdraw_application, name='withdraw_application'),
    path('applications/<int:pk>/archive/', views.archive_application, name='archive_application'),
    path('applications/<int:pk>/unarchive/', views.unarchive_application, name='unarchive_application'),
    path('applications/<int:pk>/cv/', views.application_cv, name='application_cv'),

    # Company representative: applicant review (STH-45)
    path('company/applications/', views.company_applications, name='company_applications'),
    path('company/listings/<uuid:public_id>/applicants/', views.listing_applicants, name='listing_applicants'),
    path('company/applications/<int:pk>/status/', views.update_application_status,
         name='update_application_status'),
    path('company/applications/<int:pk>/interview/', views.schedule_interview,
         name='schedule_interview'),
    path('company/applications/<int:pk>/evaluate/', views.evaluate_placement, name='evaluate_placement'),

    # The company's evaluation of a placement (company, coordinator, and the student once completed)
    path('applications/<int:pk>/evaluation/', views.placement_evaluation, name='placement_evaluation'),
]
