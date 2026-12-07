"""
Utilities for loading and converting data formats
"""
import json
import csv
import re
from typing import List, Dict, Any, Optional
from pathlib import Path


class SpellLCSLoader:
    """
    Load templates from various Spell-LCS output formats
    """
    
    @staticmethod
    def load_from_json(filepath: str) -> List[Dict]:
        """Load templates from JSON file"""
        with open(filepath, 'r') as f:
            data = json.load(f)
        
        # Handle different JSON structures
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            if 'templates' in data:
                return data['templates']
            elif 'patterns' in data:
                return data['patterns']
            else:
                # Assume dict of template_id -> template_data
                return [
                    {'id': k, **v} if isinstance(v, dict) else {'id': k, 'pattern': v}
                    for k, v in data.items()
                ]
        
        return []
    
    @staticmethod
    def load_from_csv(filepath: str) -> List[Dict]:
        """Load templates from CSV file"""
        templates = []
        
        with open(filepath, 'r') as f:
            reader = csv.DictReader(f)
            
            for idx, row in enumerate(reader):
                template = {
                    'id': row.get('id', row.get('template_id', f'TMPL_{idx:03d}')),
                    'pattern': row.get('pattern', row.get('template', '')),
                    'count': int(row.get('count', row.get('frequency', 0))),
                }
                
                # Try to parse variables if present
                if 'variables' in row:
                    try:
                        template['variables'] = json.loads(row['variables'])
                    except:
                        template['variables'] = {}
                
                templates.append(template)
        
        return templates
    
    @staticmethod
    def load_from_spell_output(filepath: str) -> List[Dict]:
        """
        Load from raw Spell algorithm output format
        Typically: template_id, pattern, [variable_positions], count
        """
        templates = []
        
        with open(filepath, 'r') as f:
            for idx, line in enumerate(f):
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                
                # Parse Spell format: pattern <*> var1 <*> var2
                # Extract variables marked with <*>
                parts = line.split('\t') if '\t' in line else [line]
                
                pattern = parts[0]
                count = int(parts[1]) if len(parts) > 1 else 0
                
                # Convert <*> placeholders to named variables
                var_count = 0
                variables = {}
                
                def replace_placeholder(match):
                    nonlocal var_count
                    var_name = f"var_{var_count}"
                    var_count += 1
                    variables[var_name] = {'values': [], 'unique_count': 0}
                    return '{' + var_name + '}'
                
                normalized_pattern = re.sub(r'<\*>', replace_placeholder, pattern)
                
                templates.append({
                    'id': f'TMPL_{idx:03d}',
                    'pattern': normalized_pattern,
                    'count': count,
                    'variables': variables
                })
        
        return templates
    
    @staticmethod
    def load_auto(filepath: str) -> List[Dict]:
        """Auto-detect format and load"""
        path = Path(filepath)
        
        if path.suffix.lower() == '.json':
            return SpellLCSLoader.load_from_json(filepath)
        elif path.suffix.lower() == '.csv':
            return SpellLCSLoader.load_from_csv(filepath)
        else:
            # Try JSON first, then raw format
            try:
                return SpellLCSLoader.load_from_json(filepath)
            except:
                return SpellLCSLoader.load_from_spell_output(filepath)


class ServiceNowDataConverter:
    """
    Convert ServiceNow export data to pipeline format
    """
    
    @staticmethod
    def convert_tickets(
        tickets_data: List[Dict],
        journal_field: str = 'work_notes',
        id_field: str = 'number',
        resolved_field: str = 'state',
        resolved_values: List[str] = ['Resolved', 'Closed', '6', '7']
    ) -> List[Dict]:
        """
        Convert ServiceNow ticket export to pipeline format
        
        Args:
            tickets_data: List of ticket records from ServiceNow
            journal_field: Field containing journal entries
            id_field: Field containing ticket ID
            resolved_field: Field indicating resolution state
            resolved_values: Values indicating resolved state
        
        Returns:
            List of tickets in pipeline format
        """
        converted = []
        
        for ticket in tickets_data:
            # Extract journal entries
            journal_text = ticket.get(journal_field, '')
            journal_entries = ServiceNowDataConverter._parse_journal_entries(journal_text)
            
            # Check resolution status
            resolved = str(ticket.get(resolved_field, '')).strip() in resolved_values
            
            converted.append({
                'id': ticket.get(id_field, ''),
                'journal_entries': journal_entries,
                'resolved': resolved,
                'resolution_time': ticket.get('resolve_time'),
                'category': ticket.get('category', ticket.get('subcategory', ''))
            })
        
        return converted
    
    @staticmethod
    def _parse_journal_entries(journal_text: str) -> List[Dict]:
        """
        Parse ServiceNow journal text into individual entries
        
        ServiceNow format typically:
        YYYY-MM-DD HH:MM:SS - Author (Additional Info)
        Entry text...
        """
        if not journal_text:
            return []
        
        entries = []
        
        # Common ServiceNow journal patterns
        # Pattern 1: Date - Author\nText
        pattern1 = r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s*-\s*([^\n]+)\n(.*?)(?=\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}|$)'
        
        # Pattern 2: Date Author\nText (without dash)
        pattern2 = r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})\s+([^\n]+)\n(.*?)(?=\d{2}/\d{2}/\d{4}|$)'
        
        for pattern in [pattern1, pattern2]:
            matches = re.findall(pattern, journal_text, re.DOTALL)
            
            if matches:
                for timestamp, author, text in matches:
                    entries.append({
                        'timestamp': timestamp.strip(),
                        'author': author.strip(),
                        'text': text.strip()
                    })
                break
        
        # Fallback: split by blank lines
        if not entries:
            parts = re.split(r'\n\s*\n', journal_text)
            for i, part in enumerate(parts):
                if part.strip():
                    entries.append({
                        'timestamp': f'entry_{i}',
                        'author': 'unknown',
                        'text': part.strip()
                    })
        
        return entries
    
    @staticmethod
    def convert_sys_journal_field(
        journal_records: List[Dict],
        tickets: List[Dict]
    ) -> List[Dict]:
        """
        Convert ServiceNow sys_journal_field table data
        
        Args:
            journal_records: Records from sys_journal_field table
            tickets: Ticket records to associate journals with
        
        Returns:
            Tickets with associated journal entries
        """
        # Group journal entries by ticket
        journal_by_ticket = {}
        
        for record in journal_records:
            ticket_id = record.get('element_id', record.get('document_key', ''))
            
            if ticket_id not in journal_by_ticket:
                journal_by_ticket[ticket_id] = []
            
            journal_by_ticket[ticket_id].append({
                'timestamp': record.get('sys_created_on', ''),
                'author': record.get('sys_created_by', ''),
                'text': record.get('value', ''),
                'field': record.get('name', '')
            })
        
        # Merge with tickets
        result = []
        for ticket in tickets:
            ticket_id = ticket.get('sys_id', ticket.get('number', ''))
            
            result.append({
                'id': ticket.get('number', ticket_id),
                'journal_entries': journal_by_ticket.get(ticket_id, []),
                'resolved': ticket.get('state') in ['6', '7', 'Resolved', 'Closed'],
                'resolution_time': ticket.get('resolve_time'),
                'category': ticket.get('category', '')
            })
        
        return result


class EncodedTicketLoader:
    """
    Load pre-encoded ticket sequences
    """
    
    @staticmethod
    def load_from_json(filepath: str) -> List[Dict]:
        """Load encoded tickets from JSON"""
        with open(filepath, 'r') as f:
            data = json.load(f)
        
        if isinstance(data, list):
            return data
        elif isinstance(data, dict) and 'tickets' in data:
            return data['tickets']
        
        return []
    
    @staticmethod
    def load_from_csv(filepath: str) -> List[Dict]:
        """
        Load from CSV where sequence is stored as JSON string
        """
        tickets = []
        
        with open(filepath, 'r') as f:
            reader = csv.DictReader(f)
            
            for row in reader:
                ticket = {
                    'ticket_id': row.get('ticket_id', row.get('id', '')),
                    'resolved': row.get('resolved', 'true').lower() == 'true',
                    'category': row.get('category', '')
                }
                
                # Parse sequence from JSON string
                if 'sequence' in row:
                    try:
                        ticket['sequence'] = json.loads(row['sequence'])
                    except:
                        ticket['sequence'] = []
                elif 'sequence_string' in row:
                    # Parse from string format: "TMPL_01 → TMPL_02 → TMPL_03"
                    seq_str = row['sequence_string']
                    steps = [s.strip() for s in seq_str.split('→')]
                    ticket['sequence'] = [
                        {'template_id': s, 'variables': {}} for s in steps if s
                    ]
                
                tickets.append(ticket)
        
        return tickets


def estimate_pipeline_cost(
    template_count: int,
    ticket_count: int,
    workflow_count_estimate: int = None
) -> Dict:
    """
    Estimate LLM costs for running the pipeline
    
    Args:
        template_count: Number of Spell-LCS templates
        ticket_count: Number of tickets to process
        workflow_count_estimate: Estimated workflows (default: template_count / 2)
    
    Returns:
        Cost breakdown by stage
    """
    if workflow_count_estimate is None:
        workflow_count_estimate = max(5, template_count // 2)
    
    # Token estimates per call (input + output)
    TOKENS_PER_TEMPLATE_ENRICHMENT = 2000
    TOKENS_PER_VARIABLE_CLASSIFICATION = 1500
    TOKENS_PER_WORKFLOW_VALIDATION = 2500
    TOKENS_PER_DECISION_EXTRACTION = 4000
    TOKENS_PER_SOP_SYNTHESIS = 6000
    
    # Pricing (per 1M tokens) - GPT-4o-mini / Claude Haiku average
    COST_PER_MILLION_TOKENS = 0.20
    
    estimates = {
        'template_enrichment': {
            'calls': (template_count + 9) // 10,  # Batches of 10
            'tokens': ((template_count + 9) // 10) * TOKENS_PER_TEMPLATE_ENRICHMENT,
        },
        'variable_classification': {
            'calls': template_count,
            'tokens': template_count * TOKENS_PER_VARIABLE_CLASSIFICATION,
        },
        'workflow_validation': {
            'calls': workflow_count_estimate,
            'tokens': workflow_count_estimate * TOKENS_PER_WORKFLOW_VALIDATION,
        },
        'decision_extraction': {
            'calls': max(1, workflow_count_estimate // 3),
            'tokens': max(1, workflow_count_estimate // 3) * TOKENS_PER_DECISION_EXTRACTION,
        },
        'sop_synthesis': {
            'calls': workflow_count_estimate,
            'tokens': workflow_count_estimate * TOKENS_PER_SOP_SYNTHESIS,
        }
    }
    
    total_tokens = sum(e['tokens'] for e in estimates.values())
    total_cost = (total_tokens / 1_000_000) * COST_PER_MILLION_TOKENS
    
    for stage, data in estimates.items():
        data['cost'] = (data['tokens'] / 1_000_000) * COST_PER_MILLION_TOKENS
    
    estimates['total'] = {
        'tokens': total_tokens,
        'cost': total_cost
    }
    
    return estimates


# =============================================================================
# EXAMPLE USAGE
# =============================================================================

if __name__ == "__main__":
    # Example: Load templates
    print("Example: Loading Spell-LCS templates")
    
    # From JSON
    # templates = SpellLCSLoader.load_from_json('spell_output.json')
    
    # From CSV
    # templates = SpellLCSLoader.load_from_csv('spell_output.csv')
    
    # Auto-detect
    # templates = SpellLCSLoader.load_auto('spell_output.json')
    
    # Example: Estimate costs
    print("\nEstimating pipeline costs for:")
    print("  - 50 templates")
    print("  - 10,000 tickets")
    
    costs = estimate_pipeline_cost(
        template_count=50,
        ticket_count=10000,
        workflow_count_estimate=25
    )
    
    print("\nCost Breakdown:")
    for stage, data in costs.items():
        if stage != 'total':
            print(f"  {stage}: {data['calls']} calls, {data['tokens']:,} tokens, ${data['cost']:.2f}")
    
    print(f"\nTotal: {costs['total']['tokens']:,} tokens, ${costs['total']['cost']:.2f}")
