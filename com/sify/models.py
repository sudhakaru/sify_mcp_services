"""
Data models for template extraction
"""
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from enum import Enum


class VariableRole(Enum):
    """Classification of variable roles in templates"""
    TARGET = "target"
    CONDITION = "condition"
    PARAMETER = "parameter"
    IDENTIFIER = "identifier"
    METRIC = "metric"
    STATUS = "status"
    UNKNOWN = "unknown"


class ActionType(Enum):
    """Types of operational actions"""
    DIAGNOSTIC = "diagnostic"
    REMEDIATION = "remediation"
    VERIFICATION = "verification"
    ESCALATION = "escalation"
    CONFIGURATION = "configuration"
    RESTART = "restart"
    COMMUNICATION = "communication"
    UNKNOWN = "unknown"


@dataclass
class ExtractedVariable:
    """A variable extracted from a template"""
    name: str
    sample_values: List[str] = field(default_factory=list)
    unique_count: int = 0
    role: VariableRole = VariableRole.UNKNOWN
    entropy: float = 0.0
    decision_importance: float = 0.0
    execution_importance: float = 0.0


@dataclass
class SpellTemplate:
    """Template extracted from Spell-LCS"""
    id: str
    pattern: str
    variables: Dict[str, ExtractedVariable] = field(default_factory=dict)
    count: int = 0
    sample_entries: List[str] = field(default_factory=list)
    
    # LLM-enriched fields
    action_type: ActionType = ActionType.UNKNOWN
    intent: str = ""
    target_system: str = ""
    typical_position: str = ""  # early/middle/late


@dataclass
class SequenceStep:
    """A single step in an encoded ticket sequence"""
    template_id: str
    template_pattern: str
    variables: Dict[str, str]  # var_name -> actual_value
    timestamp: Optional[str] = None
    author_type: str = "human"  # human/automated


@dataclass
class EncodedTicket:
    """A ticket encoded as a sequence of template steps"""
    ticket_id: str
    sequence: List[SequenceStep] = field(default_factory=list)
    sequence_string: str = ""
    resolution_success: bool = False
    resolution_time_minutes: Optional[float] = None
    category: str = ""

