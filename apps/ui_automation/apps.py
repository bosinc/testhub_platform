from django.apps import AppConfig


class UiAutomationConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.ui_automation'
    verbose_name = 'UI自动化测试'

    def ready(self):
        from django.db.models.signals import post_delete

        from .case_screenshots import remove_case_screenshots
        from .models import TestCaseExecution

        post_delete.connect(remove_case_screenshots, sender=TestCaseExecution)
