#!/usr/bin/env python3
"""
Extract Templates with Values for a Ticket

Given a ticket number, extracts journal entries and matches them to templates
with extracted variable values.

Supports both CSV and JSON input formats.

Usage:
    python extract_ticket_templates.py <ticket_number>
    python extract_ticket_templates.py INC0012345 --csv-file /path/to/journal.csv
    python extract_ticket_templates.py INC0012345 --tickets-file /path/to/tickets.json
    python extract_ticket_templates.py INC0012345 --output ticket_output.json
"""
import json
import sys
import csv
import argparse
from typing import List, Dict, Optional
from pathlib import Path

# Add parent directory to path


# Import based on environment - use direct imports in Docker, package imports locally
try:
    from sequence_encoder import TemplateSequenceEncoder
    from models import SpellTemplate, ExtractedVariable
    from loaders import SpellLCSLoader
    from servicenow_client import ServiceNowClient
except ImportError:
    # Fallback for local development
    from .sequence_encoder import TemplateSequenceEncoder
    from .models import SpellTemplate, ExtractedVariable
    from .loaders import SpellLCSLoader
    try:
        from .servicenow_client import ServiceNowClient
    except ImportError:
        ServiceNowClient = None


class TicketTemplateExtractor:
    """Extract templates with values for a given ticket"""
    
    def __init__(self, templates_file: str, tickets_file: Optional[str] = None, csv_file: Optional[str] = None):
        """
        Initialize extractor
        
        Args:
            templates_file: Path to templates JSON file
            tickets_file: Path to tickets JSON file (optional, can be set later)
            csv_file: Path to CSV file with journal entries (optional, can be set later)
        """
        self.templates_file = templates_file
        self.tickets_file = tickets_file
        self.csv_file = csv_file
        self.templates = {}
        self.encoder = None
        
    def _normalize_entry_text(self, text: str) -> str:
        """
        Normalize journal entry text to match template patterns
        
        Common normalizations:
        - Remove command prefixes
        - Normalize SR creation patterns
        - Extract command types from command outputs
        """
        import re
        
        normalized = text.strip()
        original_text = text  # Keep original for full extraction
        
        # Check if this is a command entry before removing prefix
        is_command = 'Command :' in text or text.strip().startswith('#') and 'Command' in text
        
        # Remove command prefix: "#################################################  Command :"
        normalized = re.sub(r'^#+\s*Command\s*:\s*', '', normalized, flags=re.IGNORECASE)
        
        # Normalize "New SR Created. SR Number : SR12345" to "New SR Created: SR12345"
        normalized = re.sub(r'New SR Created\.\s*SR Number\s*:\s*', 'New SR Created: ', normalized, flags=re.IGNORECASE)
        
        # Extract command type from "Command : show interface..." -> "Executed {command_type} on device {device}"
        # Pattern: "Command : {command} {device_info}"
        if is_command or normalized.strip().startswith(('show ', 'sh ', 'ping ', 'executed ', 'wirelesssnmpdetails', 'ap_status', 'su_status', 'lm_status')):
            # Extract command part - everything after "Command :" up to device prompt or end
            cmd_text = normalized.split('Command :', 1)[1] if 'Command :' in normalized else normalized
            
            # Special handling for WirelessSnmpDetails commands (they don't have device prompts)
            # Handle various input formats:
            # - WirelessSnmpDetails-AP, WirelessSnmpDetails-SU, WirelessSnmpDetails-LM
            # - WirelessSnmpDetails AP, WirelessSnmpDetails SU, WirelessSnmpDetails LM
            # - ap_status via SNMP -> WirelessSnmpDetails-AP
            # - su_status via SNMP -> WirelessSnmpDetails-SU
            # - lm_status -> WirelessSnmpDetails-LM
            if 'WirelessSnmpDetails' in cmd_text or 'ap_status via SNMP' in cmd_text.lower() or 'su_status via SNMP' in cmd_text.lower() or 'lm_status' in cmd_text.lower():
                device_type = None
                
                # Pattern 1: WirelessSnmpDetails-AP, WirelessSnmpDetails-SU, WirelessSnmpDetails-LM
                device_type_match = re.search(r'WirelessSnmpDetails-([A-Z]+)', cmd_text, re.IGNORECASE)
                if device_type_match:
                    device_type = device_type_match.group(1).upper()
                else:
                    # Pattern 2: WirelessSnmpDetails AP, WirelessSnmpDetails SU, WirelessSnmpDetails LM
                    device_type_match = re.search(r'WirelessSnmpDetails\s+([A-Z]+)', cmd_text, re.IGNORECASE)
                    if device_type_match:
                        device_type = device_type_match.group(1).upper()
                    else:
                        # Pattern 3: ap_status via SNMP -> AP (SNMP means WirelessSnmpDetails)
                        if re.search(r'ap_status\s+via\s+SNMP', cmd_text, re.IGNORECASE):
                            device_type = "AP"
                        # Pattern 4: su_status via SNMP -> SU (SNMP means WirelessSnmpDetails)
                        elif re.search(r'su_status\s+via\s+SNMP', cmd_text, re.IGNORECASE):
                            device_type = "SU"
                        # Pattern 5: lm_status -> LM (Link Manager, SNMP means WirelessSnmpDetails)
                        elif re.search(r'lm_status', cmd_text, re.IGNORECASE):
                            device_type = "LM"
                
                # Normalize all to WirelessSnmpDetails-{device_type} format
                if device_type:
                    cmd_type_for_match = f"WirelessSnmpDetails-{device_type}"
                    device = "N/A"  # Use N/A as placeholder for commands without device
                    normalized = f"Executed {cmd_type_for_match} on device {device}"
                else:
                    cmd_type_for_match = "WirelessSnmpDetails"
                    device = "N/A"
                    normalized = f"Executed {cmd_type_for_match} on device {device}"
            else:
                # Regular command processing
                # Extract device from prompt pattern: "UP-VAR-VAR-T2-ST-SBE-C1KX-R02#"
                device = None
                device_match = re.search(r'([A-Z]{2}-[A-Z]{3}-[A-Z0-9\-]+-[A-Z0-9]+)#', cmd_text)
                if device_match:
                    device = device_match.group(1)
                else:
                    # Try alternative device patterns
                    device_match = re.search(r'([A-Z]{2}-[A-Z0-9\-]{8,}-[A-Z0-9]+)#', cmd_text)
                    if device_match:
                        device = device_match.group(1)
                
                # Extract command - everything before the device prompt
                if device:
                    cmd_before_device = cmd_text.split(device + '#')[0].strip()
                else:
                    # If no device found, take first reasonable chunk
                    cmd_before_device = cmd_text.split('#')[0].strip() if '#' in cmd_text else cmd_text[:200]
                
                # Clean up command - remove extra whitespace and newlines
                cmd_before_device = ' '.join(cmd_before_device.split())
                
                # Extract command type (first few words) for template matching
                # But keep full command for values extraction
                cmd_words = cmd_before_device.split()
                if len(cmd_words) >= 2:
                    # Take first 2-4 words as command type for matching
                    cmd_type_for_match = ' '.join(cmd_words[:4])
                else:
                    cmd_type_for_match = cmd_before_device
                
                # Limit for template matching (template expects reasonable length)
                if len(cmd_type_for_match) > 100:
                    cmd_type_for_match = cmd_type_for_match[:100]
                
                # Store full command in a way we can extract it later
                # For now, use shorter version for matching
                if device:
                    normalized = f"Executed {cmd_type_for_match} on device {device}"
                else:
                    normalized = f"Executed {cmd_type_for_match}"
            
            # Store full command in the original text for later extraction
            # We'll extract it during template matching
        
        # Normalize NMS alerts: "NMS Down Alert for the Link id : 4301310816"
        # to "NMS Alert: {alert_type} - Link {link_id}"
        nms_match = re.search(r'NMS\s+(\w+)\s+Alert\s+for\s+the\s+Link\s+id\s*:\s*(\d+)', normalized, re.IGNORECASE)
        if nms_match:
            alert_type = nms_match.group(1)
            link_id = nms_match.group(2)
            normalized = f"NMS Alert: {alert_type} - Link {link_id}"
        elif re.search(r'Received\s+Alert\s+for\s+link\s+down', normalized, re.IGNORECASE):
            normalized = "NMS Alert: link down - Link unknown"
        
        # Normalize FLT status: "FLT status 100.70.108.218 : true"
        # to "FLT status: {ip} - {status}"
        flt_match = re.search(r'FLT\s+status\s+([\d\.]+)\s*:\s*(true|false)', normalized, re.IGNORECASE)
        if flt_match:
            ip = flt_match.group(1)
            status = flt_match.group(2)
            normalized = f"FLT status: {ip} - {status}"
        
        # Normalize Engineer patterns: "Engineer Rakesh Kumar (SFT0416354,9334590950) of vendor (TMI STAFFING SERVICES PVT LTD)"
        # to "Engineer {engineer_name} ({phone}) - reached Site (vendor: {vendor})"
        eng_match = re.search(r'Engineer\s+([^(]+)\s*\(([^,]+),([^)]+)\)\s+of\s+vendor\s+\(([^)]+)\)', normalized, re.IGNORECASE)
        if eng_match:
            eng_name = eng_match.group(1).strip()
            task_id = eng_match.group(2).strip()
            phone = eng_match.group(3).strip()
            vendor = eng_match.group(4).strip()
            normalized = f"Engineer {eng_name} ({phone}) - reached Site (vendor: {vendor})"
        
        # Normalize case status: "Case is in RESOLVED state from last 24 Hours, System is moving to CLOSED state"
        # to "Case {status}: System moving to CLOSED state"
        case_match = re.search(r'Case\s+is\s+in\s+(\w+)\s+state', normalized, re.IGNORECASE)
        if case_match:
            status = case_match.group(1)
            normalized = f"Case {status}: System moving to CLOSED state"
        
        # Normalize WAN Ping patterns
        if 'WAN Ping' in normalized or 'Wan Pe Ping' in normalized:
            # Extract failure info
            if 'failure' in normalized.lower():
                normalized = "WAN Ping Output - failure: PE ip missing"
            else:
                status_match = re.search(r'(Connected|Success|Failed|Timeout)', normalized, re.IGNORECASE)
                if status_match:
                    status = status_match.group(1)
                    normalized = f"WAN Ping {status}"
        
        return normalized.strip()
    
    def load_templates(self):
        """Load templates from file and merge with enriched data if available"""
        print(f"Loading templates from: {self.templates_file}")
        
        # Load templates
        templates_data = SpellLCSLoader.load_auto(self.templates_file)
        
        # Try to load enriched templates for metadata
        enriched_templates = {}
        import os
        enriched_file = os.getenv('ENRICHED_TEMPLATES_FILE', '/nfs/projects1/shared-tools/sudhakar/sop_anthropic_output.json')
        try:
            import os
            if os.path.exists(enriched_file):
                with open(enriched_file, 'r') as f:
                    enriched_data = json.load(f)
                
                # Extract templates from enriched file
                if isinstance(enriched_data, dict):
                    if 'templates' in enriched_data:
                        enriched_tmpls = enriched_data['templates']
                        if isinstance(enriched_tmpls, dict):
                            enriched_templates = enriched_tmpls
                        elif isinstance(enriched_tmpls, list):
                            enriched_templates = {t.get('id'): t for t in enriched_tmpls if t.get('id')}
                print(f"  Loaded enriched metadata for {len(enriched_templates)} templates")
        except Exception as e:
            print(f"  Warning: Could not load enriched templates: {e}")
        
        # Convert to SpellTemplate objects
        spell_templates = []
        for tmpl_data in templates_data:
            # Handle different formats
            template_id = tmpl_data.get('id', tmpl_data.get('template_id', ''))
            pattern = tmpl_data.get('pattern', tmpl_data.get('template', ''))
            variables = tmpl_data.get('variables', {})
            count = tmpl_data.get('count', tmpl_data.get('frequency', 0))
            
            # Merge with enriched template data if available
            enriched_tmpl = enriched_templates.get(template_id, {})
            if enriched_tmpl:
                tmpl_data['action_type'] = enriched_tmpl.get('action_type', '')
                tmpl_data['intent'] = enriched_tmpl.get('intent', '')
                tmpl_data['target_system'] = enriched_tmpl.get('target_system', '')
                tmpl_data['typical_position'] = enriched_tmpl.get('typical_position', '')
            
            # Convert variables dict to ExtractedVariable objects
            # ExtractedVariable is already imported at the top of the file
            extracted_vars = {}
            for var_name, var_data in variables.items():
                if isinstance(var_data, dict):
                    extracted_vars[var_name] = ExtractedVariable(
                        name=var_name,
                        role=var_data.get('role', 'unknown'),
                        unique_count=var_data.get('unique_count', 0),
                        decision_importance=var_data.get('decision_importance', 0.0),
                        execution_importance=var_data.get('execution_importance', 0.0),
                        sample_values=var_data.get('sample_values', [])
                    )
                else:
                    extracted_vars[var_name] = ExtractedVariable(name=var_name)
            
            template = SpellTemplate(
                id=template_id,
                pattern=pattern,
                variables=extracted_vars,
                count=count
            )
            spell_templates.append(template)
            self.templates[template_id] = tmpl_data
        
        print(f"  Loaded {len(spell_templates)} templates")
        
        # Initialize encoder
        self.encoder = TemplateSequenceEncoder(spell_templates)
        
        return spell_templates
    
    def find_ticket_from_csv(self, ticket_number: str, csv_file: Optional[str] = None) -> Optional[Dict]:
        """
        Find ticket by number in CSV file
        
        Args:
            ticket_number: Ticket ID to search for
            csv_file: Path to CSV file (uses self.csv_file if not provided)
        
        Returns:
            Ticket dict with journal entries, or None if not found
        """
        file_path = csv_file or self.csv_file
        
        if not file_path:
            raise ValueError("CSV file path not provided")
        
        print(f"Searching for ticket {ticket_number} in CSV: {file_path}")
        
        # Increase CSV field size limit for large fields
        csv.field_size_limit(sys.maxsize)
        
        journal_entries = []
        
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                reader = csv.reader(f)
                
                # Skip header if present
                try:
                    header = next(reader)
                except StopIteration:
                    pass
                
                row_count = 0
                for row in reader:
                    row_count += 1
                    
                    if row and len(row) > 0:
                        ticket_id = row[0].strip('"')  # Remove quotes if present
                        
                        if ticket_id == ticket_number:
                            # Parse CSV row: ticket_id, entry_type, timestamp, user, text...
                            entry_type = row[1].strip('"') if len(row) > 1 else ''
                            timestamp = row[2].strip('"') if len(row) > 2 else ''
                            user = row[3].strip('"') if len(row) > 3 else ''
                            # Text can span multiple columns
                            text = ' '.join(row[4:]).strip('"') if len(row) > 4 else ''
                            
                            journal_entries.append({
                                'text': text,
                                'timestamp': timestamp,
                                'author': user,
                                'entry_type': entry_type
                            })
                    
                    # Progress indicator
                    if row_count % 100000 == 0:
                        print(f"  Scanned {row_count:,} rows...", end='\r')
            
            if journal_entries:
                print(f"\n  Found {len(journal_entries)} journal entries for ticket {ticket_number}")
                return {
                    'id': ticket_number,
                    'journal_entries': journal_entries
                }
            else:
                print(f"  Ticket {ticket_number} not found in CSV")
                return None
                
        except Exception as e:
            print(f"Error reading CSV file: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def find_ticket_from_servicenow(self, ticket_number: str, servicenow_client: Optional[ServiceNowClient] = None) -> Optional[Dict]:
        """
        Find ticket by number using ServiceNow API
        
        Args:
            ticket_number: Ticket ID to search for
            servicenow_client: ServiceNowClient instance (creates new one if not provided)
        
        Returns:
            Ticket dict with journal entries, or None if not found
        """
        if servicenow_client is None:
            try:
                servicenow_client = ServiceNowClient()
            except Exception as e:
                print(f"Error initializing ServiceNow client: {e}")
                return None
        
        print(f"Fetching journal entries for ticket {ticket_number} from ServiceNow API...")
        
        try:
            journal_entries = servicenow_client.get_ticket_journal_entries(ticket_number)
            
            if not journal_entries:
                print(f"  No journal entries found for ticket {ticket_number}")
                return None
            
            print(f"  Found {len(journal_entries)} journal entries for ticket {ticket_number}")
            
            # Convert ServiceNow format to internal format
            converted_entries = []
            for entry in journal_entries:
                converted_entries.append({
                    'text': entry.get('value', ''),
                    'timestamp': entry.get('created_on', ''),
                    'author': entry.get('created_by', ''),
                    'field': entry.get('field', 'work_notes'),  # work_notes or comments
                    'entry_type': entry.get('field', 'work_notes')  # Keep for backward compatibility
                })
            
            return {
                'id': ticket_number,
                'journal_entries': converted_entries
            }
            
        except Exception as e:
            print(f"Error fetching from ServiceNow API: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def find_ticket(self, ticket_number: str, tickets_file: Optional[str] = None) -> Optional[Dict]:
        """
        Find ticket by number in tickets file
        
        Args:
            ticket_number: Ticket ID to search for
            tickets_file: Path to tickets JSON file (uses self.tickets_file if not provided)
        
        Returns:
            Ticket dict with journal entries, or None if not found
        """
        file_path = tickets_file or self.tickets_file
        
        if not file_path:
            raise ValueError("Tickets file path not provided")
        
        print(f"Searching for ticket {ticket_number} in: {file_path}")
        
        # Try streaming JSON first (for large files)
        try:
            import ijson
            use_ijson = True
        except ImportError:
            use_ijson = False
        
        if use_ijson:
            with open(file_path, 'rb') as f:
                try:
                    parser = ijson.items(f, 'item')
                    for ticket in parser:
                        if ticket.get('id') == ticket_number or ticket.get('ticket_id') == ticket_number:
                            print(f"  Found ticket!")
                            return ticket
                except:
                    # Try as object with 'tickets' key
                    f.seek(0)
                    parser = ijson.items(f, 'tickets.item')
                    for ticket in parser:
                        if ticket.get('id') == ticket_number or ticket.get('ticket_id') == ticket_number:
                            print(f"  Found ticket!")
                            return ticket
        else:
            # Fallback: load entire file
            print("  Loading entire file (this may take a moment for large files)...")
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            if isinstance(data, list):
                tickets = data
            elif isinstance(data, dict):
                tickets = data.get('tickets', data.get('data', []))
            else:
                tickets = []
            
            for ticket in tickets:
                if ticket.get('id') == ticket_number or ticket.get('ticket_id') == ticket_number:
                    print(f"  Found ticket!")
                    return ticket
        
        print(f"  Ticket {ticket_number} not found")
        return None
    
    def extract_templates(self, ticket: Dict) -> List[Dict]:
        """
        Extract templates with values from ticket journal entries
        
        Args:
            ticket: Ticket dict with journal_entries
        
        Returns:
            List of template matches with extracted variables
        """
        if not self.encoder:
            raise ValueError("Templates not loaded. Call load_templates() first.")
        
        journal_entries = ticket.get('journal_entries', [])
        
        if not journal_entries:
            print("  No journal entries found in ticket")
            return []
        
        print(f"  Processing {len(journal_entries)} journal entries...")
        
        # Sort entries by timestamp
        sorted_entries = sorted(
            journal_entries,
            key=lambda x: x.get('timestamp', '0')
        )
        
        results = []
        debug_info = []
        
        for entry in sorted_entries:
            entry_text = entry.get('text', '')
            if not entry_text.strip():
                continue
            
            # Preprocess entry text to normalize common patterns
            normalized_text = self._normalize_entry_text(entry_text)
            
            # Try matching original text first (preserves structure)
            match = self.encoder.match_entry_to_template(entry_text)
            if not match:
                # Fallback to normalized text
                match = self.encoder.match_entry_to_template(normalized_text)
            
            if match:
                template_id = match['template_id']
                template_info = self.templates.get(template_id, {})
                extracted_vars = match['extracted_variables'].copy()
                
                # Enhance extracted variables with full command/device if it's a command template
                if template_id == 'TMPL_026' and 'Command :' in entry_text:
                    import re
                    # Extract full command and device from original text
                    cmd_text = entry_text.split('Command :', 1)[1] if 'Command :' in entry_text else entry_text
                    
                    # Extract device from prompt pattern: "UP-VAR-VAR-T2-ST-SBE-C1KX-R02#"
                    device = None
                    device_match = re.search(r'([A-Z]{2}-[A-Z]{3}-[A-Z0-9\-]+-[A-Z0-9]+)#', cmd_text)
                    if device_match:
                        device = device_match.group(1)
                    else:
                        device_match = re.search(r'([A-Z]{2}-[A-Z0-9\-]{8,}-[A-Z0-9]+)#', cmd_text)
                        if device_match:
                            device = device_match.group(1)
                    
                    # Extract full command (everything before device prompt)
                    if device:
                        cmd_before_device = cmd_text.split(device + '#')[0].strip()
                    else:
                        cmd_before_device = cmd_text.split('#')[0].strip() if '#' in cmd_text else cmd_text[:300]
                    
                    # Clean up full command - remove extra whitespace
                    full_command = ' '.join(cmd_before_device.split())
                    if len(full_command) > 300:
                        full_command = full_command[:300] + '...'
                    
                    # Update extracted variables with full values
                    extracted_vars['command_type'] = full_command
                    if device:
                        extracted_vars['device'] = device
                
                result = {
                    'template_id': template_id,
                    'template_pattern': match['template_pattern'],
                    'extracted_variables': extracted_vars,
                    'timestamp': entry.get('timestamp'),
                    'author': entry.get('author', entry.get('user', '')),
                    'field': entry.get('field') or entry.get('entry_type', 'work_notes'),  # Preserve field/category
                    'original_text': entry_text,
                    'template_info': {
                        'action_type': template_info.get('action_type', ''),
                        'intent': template_info.get('intent', ''),
                        'target_system': template_info.get('target_system', ''),
                        'typical_position': template_info.get('typical_position', '')
                    }
                }
                results.append(result)
            else:
                # No template match - store for debugging
                debug_info.append({
                    'text_preview': entry_text[:100],
                    'length': len(entry_text)
                })
                results.append({
                    'template_id': None,
                    'template_pattern': None,
                    'extracted_variables': {},
                    'timestamp': entry.get('timestamp'),
                    'author': entry.get('author', entry.get('user', '')),
                    'original_text': entry_text,
                    'template_info': {}
                })
        
        matched_count = sum(1 for r in results if r['template_id'])
        print(f"  Matched {matched_count} of {len(results)} entries to templates")
        
        # Show debug info if no matches
        if matched_count == 0 and len(debug_info) > 0:
            print(f"\n  Debug: Sample unmatched entries:")
            for i, info in enumerate(debug_info[:3], 1):
                print(f"    {i}. Length: {info['length']}, Preview: {info['text_preview']}...")
        
        return results
    
    def format_output(self, ticket: Dict, template_matches: List[Dict]) -> Dict:
        """
        Format output as structured dictionary
        
        Args:
            ticket: Original ticket data
            template_matches: List of template matches
        
        Returns:
            Formatted output dictionary
        """
        return {
            'ticket_id': ticket.get('id', ticket.get('ticket_id', '')),
            'ticket_info': {
                'resolved': ticket.get('resolved', False),
                'resolution_time': ticket.get('resolution_time'),
                'category': ticket.get('category', '')
            },
            'total_journal_entries': len(ticket.get('journal_entries', [])),
            'matched_templates': len([m for m in template_matches if m['template_id']]),
            'template_sequence': [
                {
                    'step': idx + 1,
                    'template_id': match['template_id'],
                    'template_pattern': match['template_pattern'],
                    'variables': match['extracted_variables'],
                    'timestamp': match['timestamp'],
                    'author': match['author'],
                    'original_text': match['original_text'],
                    'template_info': match['template_info']
                }
                for idx, match in enumerate(template_matches)
            ]
        }
    
    def generate_templates_json(self, ticket: Dict, template_matches: List[Dict]) -> Dict:
        """
        Generate templates.json format with templates populated with extracted values
        
        Args:
            ticket: Ticket dictionary
            template_matches: List of template matches with extracted variables
        
        Returns:
            Dictionary in templates.json format with values populated
        """
        templates_dict = {}
        
        for match in template_matches:
            template_id = match.get('template_id')
            if not template_id:
                continue
            
            # Get original template info
            original_template = self.templates.get(template_id, {})
            pattern = match.get('template_pattern', original_template.get('pattern', ''))
            variables = match.get('extracted_variables', {})
            
            # Build template with values
            template_entry = {
                'id': template_id,
                'pattern': pattern,
                'values': {},  # Populated values from this ticket
                'original_template': {
                    'action_type': original_template.get('action_type', ''),
                    'intent': original_template.get('intent', ''),
                    'target_system': original_template.get('target_system', ''),
                    'typical_position': original_template.get('typical_position', ''),
                    'count': original_template.get('count', 0)
                },
                'extracted_from': {
                    'ticket_id': ticket.get('id', ticket.get('ticket_id', '')),
                    'timestamp': match.get('timestamp'),
                    'author': match.get('author'),
                    'field': match.get('field', 'work_notes'),
                    'original_text': match.get('original_text', '')
                }
            }
            
            # Populate values
            for var_name, var_value in variables.items():
                template_entry['values'][var_name] = var_value
            
            # Create filled pattern (pattern with values substituted)
            filled_pattern = pattern
            for var_name, var_value in variables.items():
                filled_pattern = filled_pattern.replace(f'{{{var_name}}}', str(var_value))
            template_entry['filled_pattern'] = filled_pattern
            
            # Group by template_id (if same template appears multiple times)
            if template_id not in templates_dict:
                templates_dict[template_id] = {
                    'id': template_id,
                    'pattern': pattern,
                    'original_template': template_entry['original_template'],
                    'instances': []
                }
            
            templates_dict[template_id]['instances'].append({
                'values': variables,
                'filled_pattern': filled_pattern,
                'timestamp': match.get('timestamp'),
                'author': match.get('author'),
                'original_text': match.get('original_text', ''),
                'field': match.get('field', 'work_notes')  # Preserve field/category
            })
        
        # Convert to list format
        templates_list = []
        for template_id, template_data in templates_dict.items():
            # If only one instance, flatten structure
            if len(template_data['instances']) == 1:
                instance = template_data['instances'][0]
                templates_list.append({
                    'id': template_id,
                    'pattern': template_data['pattern'],
                    'values': instance['values'],
                    'filled_pattern': instance['filled_pattern'],
                    'original_template': template_data['original_template'],
                    'extracted_from': {
                        'ticket_id': ticket.get('id', ticket.get('ticket_id', '')),
                        'timestamp': instance['timestamp'],
                        'author': instance['author'],
                        'field': instance.get('field', 'work_notes'),
                        'original_text': instance['original_text']
                    }
                })
            else:
                # Multiple instances - keep list format
                templates_list.append({
                    'id': template_id,
                    'pattern': template_data['pattern'],
                    'original_template': template_data['original_template'],
                    'instances': template_data['instances']
                })
        
        return {
            'ticket_id': ticket.get('id', ticket.get('ticket_id', '')),
            'templates': templates_list,
            'summary': {
                'total_templates': len(templates_list),
                'total_instances': sum(len(t.get('instances', [t])) for t in templates_list),
                'total_journal_entries': len(ticket.get('journal_entries', []))
            }
        }
    
    def extract_for_ticket(self, ticket_number: str, use_csv: bool = True, use_servicenow: bool = False, servicenow_client: Optional[ServiceNowClient] = None) -> Optional[Dict]:
        """
        Complete extraction pipeline for a ticket
        
        Args:
            ticket_number: Ticket ID to extract templates for
            use_csv: If True, use CSV file; if False, use JSON file
            use_servicenow: If True, fetch from ServiceNow API
            servicenow_client: ServiceNowClient instance (only needed if use_servicenow=True)
        
        Returns:
            Formatted output dictionary with templates and values, or None if ticket not found
        """
        if not self.encoder:
            self.load_templates()
        
        # Find ticket
        if use_servicenow:
            ticket = self.find_ticket_from_servicenow(ticket_number, servicenow_client)
        elif use_csv and self.csv_file:
            ticket = self.find_ticket_from_csv(ticket_number)
        else:
            ticket = self.find_ticket(ticket_number)
        
        if not ticket:
            return None
        
        # Extract templates
        template_matches = self.extract_templates(ticket)
        
        # Format output
        output = self.format_output(ticket, template_matches)
        
        return output
    
    def extract_templates_json(self, ticket_number: str, use_csv: bool = True, use_servicenow: bool = False, servicenow_client: Optional[ServiceNowClient] = None) -> Optional[Dict]:
        """
        Extract templates and generate templates.json format
        
        Args:
            ticket_number: Ticket ID to extract templates for
            use_csv: If True, use CSV file; if False, use JSON file
            use_servicenow: If True, fetch from ServiceNow API
            servicenow_client: ServiceNowClient instance (only needed if use_servicenow=True)
        
        Returns:
            Dictionary in templates.json format with values populated, or None if ticket not found
        """
        if not self.encoder:
            self.load_templates()
        
        # Find ticket
        if use_servicenow:
            ticket = self.find_ticket_from_servicenow(ticket_number, servicenow_client)
        elif use_csv and self.csv_file:
            ticket = self.find_ticket_from_csv(ticket_number)
        else:
            ticket = self.find_ticket(ticket_number)
        
        if not ticket:
            return None
        
        # Extract templates
        template_matches = self.extract_templates(ticket)
        
        # Generate templates.json format
        templates_json = self.generate_templates_json(ticket, template_matches)
        
        return templates_json
    
    def print_summary(self, output: Dict):
        """Print human-readable summary"""
        print("\n" + "=" * 80)
        print(f"TICKET: {output['ticket_id']}")
        print("=" * 80)
        print(f"Total Journal Entries: {output['total_journal_entries']}")
        print(f"Matched Templates: {output['matched_templates']}")
        print(f"Resolved: {output['ticket_info']['resolved']}")
        print(f"Category: {output['ticket_info']['category']}")
        
        print("\n" + "-" * 80)
        print("TEMPLATE SEQUENCE:")
        print("-" * 80)
        
        for step in output['template_sequence']:
            if step['template_id']:
                print(f"\nStep {step['step']}: {step['template_id']}")
                print(f"  Pattern: {step['template_pattern']}")
                if step['variables']:
                    print(f"  Variables:")
                    for var_name, var_value in step['variables'].items():
                        print(f"    {var_name}: {var_value}")
                print(f"  Timestamp: {step['timestamp']}")
                print(f"  Author: {step['author']}")
            else:
                print(f"\nStep {step['step']}: [NO TEMPLATE MATCH]")
                print(f"  Text: {step['original_text'][:100]}...")
                print(f"  Timestamp: {step['timestamp']}")


def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(
        description='Extract templates with values for a ticket',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  %(prog)s INC0012345
  %(prog)s INC0012345 --tickets-file /path/to/tickets.json
  %(prog)s INC0012345 --output ticket_output.json
  %(prog)s INC0012345 --templates-file /path/to/templates.json --tickets-file /path/to/tickets.json
        '''
    )
    
    parser.add_argument('ticket_number', help='Ticket number to extract templates for')
    parser.add_argument('--templates-file', 
                       default=None,
                       help='Path to templates JSON file (or set TEMPLATES_FILE env var)')
    parser.add_argument('--tickets-file',
                       help='Path to tickets JSON file (optional, or set TICKETS_FILE env var)')
    parser.add_argument('--csv-file',
                       default=None,
                       help='Path to CSV file with journal entries (or set CSV_FILE env var)')
    parser.add_argument('--output', '-o',
                       default=None,
                       help='Output JSON file path (or set OUTPUT_FILE env var, default: templates.json)')
    parser.add_argument('--format', choices=['detailed', 'templates'],
                       default='templates',
                       help='Output format: detailed (full ticket info) or templates (templates.json format)')
    parser.add_argument('--no-print', action='store_true',
                       help='Do not print summary to console')
    parser.add_argument('--servicenow', action='store_true',
                       help='Fetch journal entries from ServiceNow API instead of CSV/JSON files')
    parser.add_argument('--servicenow-url',
                       default=None,
                       help='ServiceNow instance URL (or set SERVICENOW_URL env var)')
    parser.add_argument('--servicenow-username',
                       help='ServiceNow username (or set SERVICENOW_USERNAME env var)')
    parser.add_argument('--servicenow-password',
                       help='ServiceNow password (or set SERVICENOW_PASSWORD env var)')
    
    args = parser.parse_args()
    
    # Check environment variables with defaults
    import os
    templates_file = args.templates_file or os.getenv('TEMPLATES_FILE')
    csv_file = args.csv_file or os.getenv('CSV_FILE')
    tickets_file = args.tickets_file or os.getenv('TICKETS_FILE')
    output_file = args.output or os.getenv('OUTPUT_FILE', 'templates.json')
    
    # Validate required templates file
    if not templates_file:
        print("Error: Templates file is required.")
        print("Set TEMPLATES_FILE environment variable or use --templates-file")
        sys.exit(1)
    
    # Initialize extractor
    extractor = TicketTemplateExtractor(
        templates_file=templates_file,
        tickets_file=tickets_file,
        csv_file=csv_file
    )
    
    # Load templates
    extractor.load_templates()
    
    # Initialize ServiceNow client if needed
    servicenow_client = None
    use_servicenow = False
    if args.servicenow:
        try:
            servicenow_url = args.servicenow_url or os.getenv('SERVICENOW_URL')
            servicenow_client = ServiceNowClient(
                base_url=servicenow_url,
                username=args.servicenow_username,
                password=args.servicenow_password
            )
            use_servicenow = True
        except ValueError as e:
            print(f"Error: {e}")
            print("\nTo use ServiceNow API, provide credentials via:")
            print("  - Environment variables: SERVICENOW_USERNAME and SERVICENOW_PASSWORD")
            print("  - Command line: --servicenow-username and --servicenow-password")
            sys.exit(1)
        except Exception as e:
            print(f"Error initializing ServiceNow client: {e}")
            sys.exit(1)
    
    # Find ticket - prefer ServiceNow if requested, then CSV, then JSON
    ticket = None
    
    if use_servicenow:
        print("Using ServiceNow API")
        ticket = extractor.find_ticket_from_servicenow(args.ticket_number, servicenow_client)
        # If ServiceNow fails, fall back to CSV/JSON
        if not ticket:
            print("ServiceNow API did not return results. Falling back to CSV/JSON files.")
            use_servicenow = False
    elif csv_file and os.path.exists(csv_file):
        print(f"Using CSV file: {csv_file}")
        ticket = extractor.find_ticket_from_csv(args.ticket_number, csv_file)
    elif tickets_file:
        print(f"Using JSON tickets file: {tickets_file}")
        ticket = extractor.find_ticket(args.ticket_number, tickets_file)
    else:
        # Try default paths from environment variables
        default_csv = os.getenv('DEFAULT_CSV_FILE')
        if default_csv and os.path.exists(default_csv):
            print(f"Using default CSV file from DEFAULT_CSV_FILE: {default_csv}")
            ticket = extractor.find_ticket_from_csv(args.ticket_number, default_csv)
        else:
            # Try JSON defaults from environment
            default_json_paths_env = os.getenv('DEFAULT_JSON_PATHS', '')
            if default_json_paths_env:
                default_json_paths = [p.strip() for p in default_json_paths_env.split(':') if p.strip()]
            else:
                # Fallback to hardcoded defaults if env var not set
                default_json_paths = [
                    '/nfs/projects1/shared-tools/sudhakar/journal_output.json',
                    '/nfs/projects1/shared-tools/sudhakar/ticket_sop/tickets.json',
                    '/nfs/projects1/shared-tools/sudhakar/tickets.json'
                ]
            
            for path in default_json_paths:
                if path and os.path.exists(path):
                    print(f"Using default JSON file: {path}")
                    ticket = extractor.find_ticket(args.ticket_number, path)
                    break
            
            if not ticket:
                print("Error: No ticket file found.")
                print("Please provide --csv-file, --tickets-file, or set CSV_FILE/TICKETS_FILE environment variables")
                sys.exit(1)
    
    if not ticket:
        print(f"Error: Ticket {args.ticket_number} not found")
        sys.exit(1)
    
    # Extract templates based on format
    if args.format == 'templates':
        # Generate templates.json format
        output = extractor.extract_templates_json(
            args.ticket_number, 
            use_csv=(csv_file is not None and not use_servicenow),
            use_servicenow=use_servicenow,
            servicenow_client=servicenow_client
        )
        
        if not output:
            print(f"Error: Ticket {args.ticket_number} not found")
            sys.exit(1)
        
        # Print summary
        if not args.no_print:
            print("\n" + "=" * 80)
            print(f"TICKET: {output['ticket_id']}")
            print("=" * 80)
            print(f"Total Templates: {output['summary']['total_templates']}")
            print(f"Total Instances: {output['summary']['total_instances']}")
            print(f"Total Journal Entries: {output['summary']['total_journal_entries']}")
            print("\n" + "-" * 80)
            print("TEMPLATES WITH VALUES:")
            print("-" * 80)
            
            for tmpl in output['templates']:
                print(f"\n{tmpl['id']}: {tmpl['pattern']}")
                if 'values' in tmpl:
                    print(f"  Values: {tmpl['values']}")
                    print(f"  Filled: {tmpl['filled_pattern']}")
                elif 'instances' in tmpl:
                    print(f"  Instances: {len(tmpl['instances'])}")
                    for idx, inst in enumerate(tmpl['instances'][:3], 1):
                        print(f"    {idx}. Values: {inst['values']}")
                        print(f"       Filled: {inst['filled_pattern']}")
        
        # Save to file
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print(f"\n✅ Templates saved to: {output_file}")
        
    else:
        # Detailed format
        template_matches = extractor.extract_templates(ticket)
        output = extractor.format_output(ticket, template_matches)
        
        # Print summary
        if not args.no_print:
            extractor.print_summary(output)
        
        # Save to file
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print(f"\n✅ Output saved to: {output_file}")
    
    return output


if __name__ == '__main__':
    main()

