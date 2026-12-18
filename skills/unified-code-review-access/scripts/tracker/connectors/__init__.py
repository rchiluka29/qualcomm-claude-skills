"""Read-only connectors. Each converts a platform into normalized WorkItems."""

from .base import Connector, ConnectorResult, build_connector

__all__ = ["Connector", "ConnectorResult", "build_connector"]
