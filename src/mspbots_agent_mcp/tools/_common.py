from .._json import error_envelope

NO_TOKEN = error_envelope(
    "not_configured",
    "No Agent Platform credentials. Send the X-API-Key, X-MSP-Tenant-Id, and X-MSP-Host headers.",
    False,
)

# PRD-22711: one statement of the connector tool default, appended to the upload_agent,
# list_connector_tools and set_connector_tools descriptions (and said the same way in README.md).
CONNECTOR_TOOLS_DEFAULT_SENTENCE = (
    "A connector attached by mspbotsagent_upload_agent starts with all tools on "
    "(tools it declares default-off excepted); one added later to an existing agent "
    "starts all off. History logs only real changes."
)
