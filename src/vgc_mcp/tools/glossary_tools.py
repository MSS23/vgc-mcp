"""MCP tools for VGC glossary and term explanations."""

from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from vgc_mcp_core.config import logger
from vgc_mcp_core.data.glossary_data import VGC_GLOSSARY
from vgc_mcp_core.tools.interaction_handlers import check_interaction
from vgc_mcp_core.utils.errors import ErrorCodes, api_error, error_response


def register_glossary_tools(mcp: FastMCP) -> None:
    """Register VGC glossary tools."""

    @mcp.tool(
        title="Explain VGC Term",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )
    async def explain_vgc_term(
        term: Annotated[str, Field(description="VGC term, move, ability or terrain to explain", min_length=1)],
        grounded: Annotated[bool | None, Field(description="Is the Pokemon affected by terrain grounded?")] = None,
        max_hp: Annotated[int | None, Field(ge=1, description="Maximum HP for Grassy Terrain recovery")] = None,
        prankster: Annotated[bool | None, Field(description="Does Prankster boost Encore or Parting Shot?")] = None,
        opposing_dark: Annotated[bool | None, Field(description="Is the direct target an opposing Dark type?")] = None,
    ) -> dict[str, Any]:
        """Explain a VGC/Pokemon competitive term in simple language.

        Check Prankster Encore or Parting Shot, Lightning Rod, Misty Terrain
        status, Psychic Terrain priority or Grassy Terrain recovery.
        Returns a glossary explanation with why it matters, common
        patterns, an example, and related terms. Fuzzy-matches the term and
        suggests alternatives when it isn't found.
        """
        try:
            term_lower = " ".join(term.lower().replace("-", " ").split())
            if not term_lower:
                return error_response(ErrorCodes.INVALID_PARAMETER, "Enter a VGC term.")

            # Try exact match first
            if term_lower in VGC_GLOSSARY:
                term_data = VGC_GLOSSARY[term_lower]
            else:
                # Try fuzzy matching
                found = False
                for key, data in VGC_GLOSSARY.items():
                    if term_lower in key or key in term_lower or term_lower in data["term"].lower():
                        term_data = data
                        found = True
                        break

                if not found:
                    # Suggest similar terms
                    suggestions = []
                    for key in VGC_GLOSSARY.keys():
                        if term_lower[0] == key[0] or any(c in key for c in term_lower[:3]):
                            suggestions.append(key)

                    return error_response(ErrorCodes.POKEMON_NOT_FOUND, f"Term '{term}' not found in glossary", suggestions=suggestions[:5], available_terms=list(VGC_GLOSSARY.keys())[:20])

            # Build markdown output
            markdown_lines = [
                f"## Term: {term_data['term']}",
                "",
                "### Simple Explanation",
                term_data["simple_explanation"],
                "",
                "### Why It Matters",
                term_data["why_it_matters"],
                ""
            ]

            interaction = check_interaction(term_data["term"], grounded=grounded, max_hp=max_hp,
                                            prankster=prankster, opposing_dark=opposing_dark)
            if interaction:
                markdown_lines.extend(["### Your situation", interaction["summary"], ""])

            # Add common patterns
            if term_data.get("common_patterns"):
                markdown_lines.extend([
                    "### Common Patterns",
                    "| Pattern | Name | Use Case |",
                    "|---------|------|----------|"
                ])
                for pattern in term_data["common_patterns"]:
                    markdown_lines.append(
                        f"| {pattern['pattern']} | {pattern['name']} | {pattern['use_case']} |"
                    )
                markdown_lines.append("")

            # Add example
            if term_data.get("example"):
                markdown_lines.extend([
                    "### Example",
                    f'"{term_data["example"]}"',
                    ""
                ])

            # Add related terms
            if term_data.get("related_terms"):
                markdown_lines.append("### Related Terms")
                related = ", ".join([f"`{t}`" for t in term_data["related_terms"]])
                markdown_lines.append(related)

            response: dict[str, Any] = {
                "term": term_data["term"],
                "simple_explanation": term_data["simple_explanation"],
                "why_it_matters": term_data["why_it_matters"],
                "common_patterns": term_data.get("common_patterns", []),
                "example": term_data.get("example"),
                "related_terms": term_data.get("related_terms", []),
                "markdown_summary": "\n".join(markdown_lines)
            }

            if interaction:
                response["interaction"] = interaction
            return response

        except Exception as e:
            logger.error(f"Error in explain_vgc_term: {e}", exc_info=True)
            return api_error(str(e))
