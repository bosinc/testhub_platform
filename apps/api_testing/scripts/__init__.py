"""Isolated Python worker and bounded HTTP primitives, shared by authorized entry points.

Process supervision currently requires a non-root POSIX host. These primitives
do not grant authorization; Django entry points use scripting.
"""
