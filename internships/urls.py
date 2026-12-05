from django.urls import path
from . import views

urlpatterns = [
    path('browse/', views.browse_internships, name='browse_internships'),
    path('apply/<int:pk>/', views.apply_internship, name='apply_internship'),
    path('recommended/', views.recommended_internships, name='recommended_internships'),
    path('my-applications/', views.my_applications, name='my_applications'),  
    path('profile/', views.student_profile, name='student_profile'),
    path('applications/<int:pk>/withdraw/', views.withdraw_application, name='withdraw_application'),
    path('applications/<int:pk>/archive/', views.archive_application, name='archive_application'),

    # Company representative: applicant review (STH-45)
    path('company/applications/', views.company_applications, name='company_applications'),
    path('company/listings/<int:pk>/applicants/', views.listing_applicants, name='listing_applicants'),
    path('company/applications/<int:pk>/status/', views.update_application_status,
         name='update_application_status'),
]
