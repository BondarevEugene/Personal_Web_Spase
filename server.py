# ==============================================================================
# PROJECT: OMNIFACTORY PLATFORM
# MODULE: Application Entry Point
# FILE: server.py
#
# AUTHOR: Yevhenii Bondariev
# ARCHITECT: OpenAI GPT-5.5
#
# PURPOSE
# ------------------------------------------------------------------------------
# Главная точка входа платформы.
# ==============================================================================
#
# VERSION: 2.0.0
# ==============================================================================

from fastapi import FastAPI

from core.lifespan import lifespan
from core.middleware import setup_middleware
from core.static import mount_static

# ------------------------------------------------------------------------------
# Routers
# ------------------------------------------------------------------------------
from routers.home import router as home_router
from routers.admin import router as admin_router
from routers.platform_roles import router as platform_roles_router
from routers.client_cloud import router as client_cloud_router
from routers.cloud_hub import router as cloud_hub_router
from routers.managed_web import router as managed_web_router
from routers.mobile_release_studio import router as mobile_release_studio_router
from routers.control_mobile import router as control_mobile_router
from routers.control_release_studio import router as control_release_studio_router
from routers.bot_directory import api as bot_directory_api, pages as bot_directory_pages
from routers.bot_api_v2 import api as bot_api_v2, pages as bot_api_v2_pages

from pathlib import Path
from fastapi.staticfiles import StaticFiles
from omni_site.router import router as studio_router
from omni_site.automation_flagship_routes import router as automation_flagship_router
from omni_site.blueprint_export import router as blueprint_export_router
from omni_site.blueprint_projects import router as blueprint_projects_router
from omni_site.blueprint_graph_import import router as blueprint_graph_import_router
from omni_site.blueprint_handoff import router as blueprint_handoff_router
from omni_site.graph_project_view import router as graph_project_view_router
from omni_site.search_discovery import router as public_search_router
from omni_site.telegram_leads import router as studio_leads_router
from api.simple_builder import router as simple_builder_router
from api.product_factory import router as product_factory_router
from api.builder_projects import router as builder_projects_router
from api.automation import router as automation_router, WEBHOOKS as automation_webhook_router
from api.automation_connections import router as automation_connections_router
from api.automation_oauth import router as automation_oauth_router
from api.cloud_deploy import router as cloud_deploy_router
from api.railway_connections import router as railway_connections_router
from api.bot_lab import router as bot_lab_router
from api.cloud_provision import router as provision_router
from api.railway_resources import router as railway_resources_router
from api.bot_security import router as bot_security_router
from api.cloud_releases import router as cloud_releases_router
from api.telegram_runtime import router as telegram_runtime_router
from api.graph_operations import router as graph_operations_router
from api.railway_fleet import router as railway_fleet_router
from portal.client_decisions import router as client_decisions_router
from portal.project_dialogue import (
    customer_router as project_dialogue_customer_router,
    operator_router as project_dialogue_operator_router,
)
from portal.project_archive import router as project_archive_router
from portal.workspace_center import router as workspace_center_router
from portal.routes import router as customer_portal_router
from portal.account_security import router as account_security_router
from portal.technical_api import router as technical_api_router
from portal.footer_admin import router as footer_admin_router
from portal.billing_routes import router as customer_billing_router
from portal.finance_center import router as customer_finance_router
from portal.reporting_routes import router as reporting_router
from portal.reporting_bank_routes import router as reporting_bank_router
from portal.reporting_treasury_routes import router as reporting_treasury_router
from portal.reporting_stars_routes import router as reporting_stars_router
from portal.reporting_bot_stars_routes import router as reporting_bot_stars_router
from portal.reporting_order_economics_routes import router as reporting_order_economics_router
from portal.reporting_order_quality_routes import router as reporting_order_quality_router
from portal.reporting_railway_routes import router as reporting_railway_router
from portal.accounting_admin import router as accounting_router
from portal.support_admin import router as support_admin_router
from portal.fleet_direct import router as direct_fleet_router
from portal.bot_control_routes import router as bot_control_router
from portal.bot_commerce_routes import router as bot_commerce_router
from portal.bot_channel_routes import router as bot_channel_router
from portal.telegram_service import router as studio_support_router
from portal.growth_admin import router as growth_admin_router
from portal.growth_marketing import router as growth_marketing_router
from portal.public_content_admin import router as public_content_router
from portal.creative_studio_admin import router as creative_studio_router
from portal.client_projects import router as client_projects_router, operator_router as operator_projects_router
from portal.project_draft_kit import router as project_draft_kit_router
from portal.graph_checks import router as graph_checks_router
from portal.graph_pilot import router as graph_pilot_router
from portal.process_canvas_routes import router as process_canvas_router
from portal.graph_versions import router as graph_versions_router
from portal.project_finance import router as project_finance_router
from portal.project_attachments import (customer_router as customer_attachments_router,
                                       operator_router as operator_attachments_router)
from portal.project_diff import router as project_diff_router
from portal.project_documents import (customer_router as project_documents_router,
                                      operator_router as project_documents_operator_router,
                                      inbox_router as customer_inbox_router)

# ------------------------------------------------------------------------------
# APP
# ------------------------------------------------------------------------------
app = FastAPI(
    title="OMNIFACTORY Platform",
    description="AI Development Platform",
    version="2.0.0",
    lifespan=lifespan,
)

# ------------------------------------------------------------------------------
# Infrastructure
# ------------------------------------------------------------------------------
setup_middleware(app)
mount_static(app)

# ------------------------------------------------------------------------------
# Include Routers
# ------------------------------------------------------------------------------
app.include_router(home_router)
app.include_router(accounting_router)
app.include_router(bot_directory_pages)
app.include_router(bot_api_v2_pages)
app.include_router(cloud_hub_router)
app.include_router(managed_web_router)
app.include_router(mobile_release_studio_router)
app.include_router(control_mobile_router)
app.include_router(control_release_studio_router)
app.include_router(client_cloud_router)
app.include_router(platform_roles_router)
app.include_router(technical_api_router)
app.include_router(footer_admin_router)
app.include_router(bot_channel_router)
app.include_router(bot_control_router)
app.include_router(bot_commerce_router)
app.include_router(reporting_router)
app.include_router(reporting_bank_router)
app.include_router(reporting_treasury_router)
app.include_router(reporting_stars_router)
app.include_router(reporting_bot_stars_router)
app.include_router(reporting_order_economics_router)
app.include_router(reporting_order_quality_router)
app.include_router(reporting_railway_router)
app.include_router(admin_router)
app.include_router(bot_directory_api, include_in_schema=False)
app.include_router(bot_api_v2, include_in_schema=False)

# Публичный сайт студии OmniFactory
app.mount(
    "/studio-assets",
    StaticFiles(
        directory=str(
            Path(__file__).resolve().parent
            / "omni_site"
            / "static"
        )
    ),
    name="studio-assets",
)

app.include_router(studio_router)
app.include_router(automation_flagship_router)
app.include_router(blueprint_export_router)
app.include_router(blueprint_projects_router)
app.include_router(blueprint_graph_import_router)
app.include_router(blueprint_handoff_router)
app.include_router(graph_project_view_router)
app.include_router(graph_versions_router)
app.include_router(graph_pilot_router)
app.include_router(process_canvas_router)
app.include_router(graph_checks_router)
app.include_router(public_search_router)
app.include_router(studio_leads_router)
app.include_router(simple_builder_router)
app.include_router(product_factory_router)
app.include_router(builder_projects_router)
app.include_router(automation_router)
app.include_router(automation_connections_router)
app.include_router(automation_oauth_router)
app.include_router(automation_webhook_router)
app.include_router(cloud_deploy_router)
app.include_router(railway_connections_router)
app.include_router(bot_lab_router)
app.include_router(provision_router)
app.include_router(railway_resources_router)
app.include_router(bot_security_router)
app.include_router(cloud_releases_router)
app.include_router(telegram_runtime_router)
app.include_router(graph_operations_router)
app.include_router(railway_fleet_router)
app.include_router(direct_fleet_router)
app.include_router(customer_portal_router)
app.include_router(workspace_center_router)
app.include_router(project_archive_router)
app.include_router(project_dialogue_customer_router)
app.include_router(project_dialogue_operator_router)
app.include_router(client_decisions_router)
app.include_router(account_security_router)
app.include_router(customer_billing_router)
app.include_router(customer_finance_router)
app.include_router(support_admin_router)
app.include_router(studio_support_router)
app.include_router(growth_admin_router)
app.include_router(growth_marketing_router)
app.include_router(public_content_router)
app.include_router(creative_studio_router)
app.include_router(client_projects_router)
app.include_router(operator_projects_router)
app.include_router(project_finance_router)
app.include_router(project_draft_kit_router)
app.include_router(project_documents_router)
app.include_router(project_diff_router)
app.include_router(project_documents_operator_router)
app.include_router(customer_inbox_router)
app.include_router(customer_attachments_router)
app.include_router(operator_attachments_router)

# ------------------------------------------------------------------------------
# HEALTH CHECK
# ------------------------------------------------------------------------------
@app.get("/health", tags=["System"])
async def health():
    return {
        "status": "ok",
        "platform": "OMNIFACTORY",
        "version": "2.0.0",
        "platform_ui": "studio-v3-platform",
        "customer_portal": "accounts-v1"
    }