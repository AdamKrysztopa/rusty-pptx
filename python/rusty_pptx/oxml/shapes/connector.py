"""lxml custom element classes for XML elements related to the Connector shape."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.shapes.shared import BaseShapeElement
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_Connector(BaseShapeElement):
    """A line/connector shape `p:cxnSp` element"""

    new_cxnSp = classmethod(_native._ct_connector_new_cxnsp)


__all__ = ["CT_Connector"]


class CT_Connection(BaseShapeElement):
    """XML element class for CT_Connection."""


class CT_ConnectorNonVisual(BaseOxmlElement):
    """XML element class for CT_ConnectorNonVisual."""


class CT_NonVisualConnectorProperties(BaseOxmlElement):
    """XML element class for CT_NonVisualConnectorProperties."""


__all__.extend(
    ["CT_Connection", "CT_ConnectorNonVisual", "CT_NonVisualConnectorProperties"]
)

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Connection": CT_Connection,
    "CT_Connector": CT_Connector,
    "CT_ConnectorNonVisual": CT_ConnectorNonVisual,
    "CT_NonVisualConnectorProperties": CT_NonVisualConnectorProperties,
}
