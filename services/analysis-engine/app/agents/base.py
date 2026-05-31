"""
Base class for all analysis agents.

Agents are stateless, idempotent functions that take a document (or chunk)
and return structured output. They are orchestrated by the Analysis Engine.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict
import uuid
from datetime import datetime

class BaseAgent(ABC):
    """Abstract base class for all analysis agents."""
    
    name: str = "base_agent"
    description: str = "Base agent"
    
    @abstractmethod
    async def run(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], chunk_texts: list[str], context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute the agent's logic.
        
        Args:
            document_id: The UUID of the document being analyzed.
            chunk_ids: List of UUIDs of chunks to process.
            chunk_texts: List of actual chunk text content.
            context: Additional context (e.g., tenant_id, user preferences).
            
        Returns:
            A dictionary containing the agent's output.
        """
        pass
    
    @abstractmethod
    async def validate_input(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], chunk_texts: list[str]) -> bool:
        """
        Validate that the input is suitable for this agent.
        
        Returns:
            True if valid, False otherwise.
        """
        pass