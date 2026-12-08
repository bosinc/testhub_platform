from collections import Counter

from django.db import models
from django.db.models import Count
from django.utils import timezone
from apps.users.models import User
from apps.projects.models import Project
from apps.testcases.models import TestCase
from apps.versions.models import Version


def build_run_progress(counts, total):
    """按执行状态计数生成整组或筛选后的进度。"""
    stats = {'total': total}
    stats.update({status: counts.get(status, 0) for status, _ in TestRunCase.STATUS_CHOICES})
    stats['tested'] = stats['passed'] + stats['failed'] + stats['blocked'] + stats['skipped']
    stats['progress'] = round((stats['tested'] / total) * 100, 1) if total else 0
    return stats


class TestPlan(models.Model):
    """测试计划"""
    name = models.CharField(max_length=200, verbose_name='计划名称')
    description = models.TextField(blank=True, verbose_name='计划描述')
    projects = models.ManyToManyField(Project, blank=True, related_name='test_plans', verbose_name='关联项目')
    version = models.ForeignKey(Version, on_delete=models.CASCADE, null=True, blank=True, related_name='test_plans', verbose_name='关联版本')
    creator = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_plans', verbose_name='创建者')
    assignees = models.ManyToManyField(User, blank=True, related_name='assigned_plans', verbose_name='指派给')
    is_active = models.BooleanField(default=True, verbose_name='是否激活')
    created_at = models.DateTimeField(default=timezone.now, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    
    class Meta:
        db_table = 'test_plans'
        verbose_name = '测试计划'
        verbose_name_plural = '测试计划'
        ordering = ['-created_at']

class TestRun(models.Model):
    """测试执行"""
    STATUS_CHOICES = [
        ('untested', '未测试'),
        ('in_progress', '进行中'),
        ('completed', '已完成'),
        ('blocked', '阻塞'),
    ]
    
    name = models.CharField(max_length=200, verbose_name='执行名称')
    description = models.TextField(blank=True, verbose_name='执行描述')
    test_plan = models.ForeignKey(TestPlan, on_delete=models.CASCADE, related_name='test_runs', verbose_name='测试计划')
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='test_runs', verbose_name='关联项目')
    version = models.ForeignKey(Version, on_delete=models.CASCADE, null=True, blank=True, related_name='test_runs', verbose_name='关联版本')
    testcases = models.ManyToManyField(TestCase, through='TestRunCase', related_name='test_runs', verbose_name='测试用例')
    assignee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='assigned_runs', verbose_name='执行人')
    creator = models.ForeignKey(User, on_delete=models.CASCADE, related_name='created_runs', verbose_name='创建者')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='untested', verbose_name='状态')
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='开始时间')
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name='完成时间')
    due_date = models.DateTimeField(null=True, blank=True, verbose_name='截止日期')
    created_at = models.DateTimeField(default=timezone.now, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    
    class Meta:
        db_table = 'test_runs'
        verbose_name = '测试执行'
        verbose_name_plural = '测试执行'
        ordering = ['-created_at']
    
    @property
    def progress_stats(self):
        """执行进度统计"""
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('run_cases')
        if prefetched is not None:
            counts = Counter(run_case.status for run_case in prefetched)
            total = len(prefetched)
        else:
            rows = self.run_cases.values('status').annotate(count=Count('id'))
            counts = {row['status']: row['count'] for row in rows}
            total = sum(counts.values())

        return build_run_progress(counts, total)

class TestRunCase(models.Model):
    """测试执行用例"""
    STATUS_CHOICES = [
        ('untested', '未测试'),
        ('passed', '通过'),
        ('failed', '失败'),
        ('blocked', '阻塞'),
        ('skipped', '跳过'),
    ]
    
    PRIORITY_CHOICES = [
        ('low', '低'),
        ('medium', '中'),
        ('high', '高'),
        ('critical', '紧急'),
    ]
    
    test_run = models.ForeignKey(TestRun, on_delete=models.CASCADE, related_name='run_cases', verbose_name='测试执行')
    testcase = models.ForeignKey(TestCase, on_delete=models.CASCADE, verbose_name='测试用例')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='untested', verbose_name='执行状态')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium', verbose_name='优先级')
    actual_result = models.TextField(blank=True, verbose_name='实际结果')
    comments = models.TextField(blank=True, verbose_name='备注')
    defects = models.JSONField(default=list, verbose_name='关联缺陷')  # 存储缺陷ID列表
    elapsed_time = models.DurationField(null=True, blank=True, verbose_name='执行耗时')
    executed_by = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, verbose_name='执行者')
    executed_at = models.DateTimeField(null=True, blank=True, verbose_name='执行时间')
    created_at = models.DateTimeField(default=timezone.now, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    
    class Meta:
        db_table = 'test_run_cases'
        unique_together = ['test_run', 'testcase']
        verbose_name = '测试执行用例'
        verbose_name_plural = '测试执行用例'
        ordering = ['testcase__id']

class TestRunCaseStepResult(models.Model):
    """计划内的步骤结果：直接关联原步骤，不保存步骤快照或历史。"""
    run_case = models.ForeignKey(TestRunCase, on_delete=models.CASCADE, related_name='step_results')
    step = models.ForeignKey('testcases.TestCaseStep', on_delete=models.CASCADE, related_name='execution_results')
    status = models.CharField(max_length=20, choices=TestRunCase.STATUS_CHOICES, default='untested')
    actual_result = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'test_run_case_step_results'
        constraints = [models.UniqueConstraint(fields=['run_case', 'step'], name='unique_run_case_step_result')]
        ordering = ['step__sort_order', 'step_id']
        verbose_name = '步骤执行结果'
        verbose_name_plural = '步骤执行结果'


class TestRunCaseHistory(models.Model):
    """测试执行历史"""
    run_case = models.ForeignKey(TestRunCase, on_delete=models.CASCADE, related_name='history', verbose_name='执行用例')
    status = models.CharField(max_length=20, choices=TestRunCase.STATUS_CHOICES, verbose_name='执行状态')
    actual_result = models.TextField(blank=True, verbose_name='实际结果')
    comments = models.TextField(blank=True, verbose_name='备注')
    executed_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='执行者')
    executed_at = models.DateTimeField(default=timezone.now, verbose_name='执行时间')
    
    class Meta:
        db_table = 'test_run_case_history'
        verbose_name = '测试执行历史'
        verbose_name_plural = '测试执行历史'
        ordering = ['-executed_at']
