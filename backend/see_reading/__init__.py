"""Meal-photo reading ported from SODIET See (see_flt `main`), used by /api/v2.

One model call reads the photo; recipe matching stays food_id_agent's. The
output keeps the PipelineOutput shape, so the dashboard, compute_consumption
and approval work unchanged.
"""
