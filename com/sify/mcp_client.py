#!/usr/bin/env python3
"""
MCP Client for Ticket Template Extractor

Simple client to extract templates by passing ticket number.

Usage:
    python -m com.sify.mcp_client CS4539394M
    
    Or with streaming:
    python -m com.sify.mcp_client CS4539394M --stream
"""
import os
import sys
import json
import argparse
import requests
from typing import Optional, Dict, Any


class MCPClient:
    """Simple MCP client for ticket template extraction"""
    
    def __init__(self, base_url: Optional[str] = None):
        """
        Initialize MCP client
        
        Args:
            base_url: MCP server URL (or set MCP_SERVER_URL env var)
        """
        self.base_url = (base_url or os.getenv('MCP_SERVER_URL', 'http://localhost:8050')).rstrip('/')
    
    def extract_templates(
        self,
        ticket_number: str,
        templates_file: Optional[str] = None,
        output_file: Optional[str] = None,
        use_servicenow: bool = True
    ) -> Dict[str, Any]:
        """
        Extract templates for a ticket
        
        Args:
            ticket_number: Ticket number
            templates_file: Optional templates file path
            output_file: Optional output file path
            use_servicenow: Use ServiceNow API
        
        Returns:
            Extraction result with templates
        """
        url = f"{self.base_url}/extract"
        payload = {
            "ticket_number": ticket_number,
            "use_servicenow": use_servicenow
        }
        
        if templates_file:
            payload["templates_file"] = templates_file
        if output_file:
            payload["output_file"] = output_file
        
        try:
            response = requests.post(url, json=payload, timeout=300)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": str(e)}
    
    def extract_templates_stream(
        self,
        ticket_number: str,
        templates_file: Optional[str] = None,
        use_servicenow: bool = True
    ):
        """
        Extract templates with SSE streaming
        
        Args:
            ticket_number: Ticket number
            templates_file: Optional templates file path
            use_servicenow: Use ServiceNow API
        
        Yields:
            Stream events
        """
        url = f"{self.base_url}/extract/stream"
        params = {
            "ticket_number": ticket_number,
            "use_servicenow": use_servicenow
        }
        
        if templates_file:
            params["templates_file"] = templates_file
        
        try:
            response = requests.get(url, params=params, stream=True, timeout=300)
            response.raise_for_status()
            
            for line in response.iter_lines():
                if line:
                    line_str = line.decode('utf-8')
                    if line_str.startswith('data: '):
                        data_str = line_str[6:]  # Remove 'data: ' prefix
                        try:
                            data = json.loads(data_str)
                            yield data
                        except json.JSONDecodeError:
                            pass
        except requests.exceptions.RequestException as e:
            yield {"type": "error", "message": str(e)}
    
    def update_case(
        self,
        case_number: str,
        comments: str,
        state: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Update a case with comments using the external ServiceNow integration API

        Args:
            case_number: Case number (e.g., CS4860159M)
            comments: FLT template name (resolved server-side from flt_template.json)
            state: Optional case state, e.g. IN-PROGRESS

        Returns:
            Update result with status, correlationid, sys_id, etc.
        """
        url = f"{self.base_url}/cases/update"
        payload: Dict[str, Any] = {
            "caseNumber": case_number,
            "comments": comments,
        }
        if state is not None and str(state).strip():
            payload["state"] = str(state).strip()
        
        try:
            response = requests.post(url, json=payload, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": str(e)}
    
    def get_journal_entries(
        self,
        case_number: str,
        command: str,
        use_servicenow: bool = True,
        output_file: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get journal entries filtered by command for a specific case
        
        Args:
            case_number: Case number (e.g., CS4539394M)
            command: Command to filter by (e.g., 'ping', 'show ip route', 'WirelessSnmpDetails-AP')
            use_servicenow: Use ServiceNow API (default: True)
            output_file: Optional output file path
        
        Returns:
            Dictionary with filtered journal entries matching the command
        """
        url = f"{self.base_url}/getJournalEntries"
        payload = {
            "case_number": case_number,
            "command": command,
            "use_servicenow": use_servicenow
        }
        
        if output_file:
            payload["output_file"] = output_file
        
        try:
            response = requests.post(url, json=payload, timeout=300)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": str(e)}


def main():
    parser = argparse.ArgumentParser(
        description='Extract templates for a ServiceNow ticket',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  # Extract templates (JSON response)
  python mcp_client.py CS4539394M
  
  # Extract with streaming
  python mcp_client.py CS4539394M --stream
  
  # Update a case with comments
  python mcp_client.py --update-case CS4860159M --comments "UpdateCase Comments Sample 1"
  
  # Get journal entries filtered by command
  python mcp_client.py CS4539394M --get-journal-entries --command "ping vrf"
  python mcp_client.py CS4539394M --get-journal-entries --command "WirelessSnmpDetails-AP"
  
  # Get journal entries and save to file
  python mcp_client.py CS4539394M --get-journal-entries --command "ping vrf" --output-file /path/to/output.json
  
  # Custom server URL
  export MCP_SERVER_URL=http://localhost:8050
  python mcp_client.py CS4539394M
        '''
    )
    
    parser.add_argument(
        'ticket_number',
        nargs='?',
        help='ServiceNow ticket number (required for extract operations)'
    )
    parser.add_argument(
        '--update-case',
        dest='update_case_number',
        help='Case number to update (use with --comments)'
    )
    parser.add_argument(
        '--comments',
        help='Comments to add to the case (required for update-case)'
    )
    parser.add_argument(
        '--get-journal-entries',
        dest='get_journal_entries',
        action='store_true',
        help='Get journal entries filtered by command (use with --command)'
    )
    parser.add_argument(
        '--command',
        help='Command to filter journal entries (required for --get-journal-entries)'
    )
    parser.add_argument(
        '--server-url',
        default=None,
        help='MCP server URL (or set MCP_SERVER_URL env var)'
    )
    parser.add_argument(
        '--templates-file',
        help='Templates file path (or set TEMPLATES_FILE env var)'
    )
    parser.add_argument(
        '--output-file',
        help='Output file path (or set OUTPUT_FILE env var)'
    )
    parser.add_argument(
        '--stream',
        action='store_true',
        help='Use streaming response (SSE)'
    )
    parser.add_argument(
        '--no-servicenow',
        action='store_true',
        help='Don\'t use ServiceNow API (use CSV/JSON files)'
    )
    
    args = parser.parse_args()
    
    # Initialize client
    client = MCPClient(base_url=args.server_url)
    
    # Handle update case operation
    if args.update_case_number:
        if not args.comments:
            print("❌ Error: --comments is required when using --update-case")
            sys.exit(1)
        
        print(f"Updating case {args.update_case_number} with comments...")
        result = client.update_case(
            case_number=args.update_case_number,
            comments=args.comments
        )
        
        if isinstance(result, dict):
            if result.get('status') == 'error' or result.get('error'):
                print(f"❌ Error: {result.get('error', 'Unknown error')}")
                sys.exit(1)
            
            # Print result
            print("\n✅ Case updated successfully!")
            print(json.dumps(result, indent=2))
        else:
            print(json.dumps(result, indent=2))
        
        return
    
    # Handle get journal entries operation
    if args.get_journal_entries:
        if not args.ticket_number:
            print("❌ Error: ticket_number is required when using --get-journal-entries")
            sys.exit(1)
        if not args.command:
            print("❌ Error: --command is required when using --get-journal-entries")
            sys.exit(1)
        
        print(f"Getting journal entries for case {args.ticket_number} with command '{args.command}'...")
        result = client.get_journal_entries(
            case_number=args.ticket_number,
            command=args.command,
            use_servicenow=not args.no_servicenow,
            output_file=args.output_file
        )
        
        if isinstance(result, dict):
            if result.get('status') == 'error' or result.get('error'):
                print(f"❌ Error: {result.get('error', 'Unknown error')}")
                sys.exit(1)
            
            # Print result
            print(f"\n✅ Found {result.get('entries_count', 0)} matching entries")
            if result.get('output_file'):
                print(f"📄 Output saved to: {result.get('output_file')}")
            if result.get('output_file_error'):
                print(f"⚠️  Warning: {result.get('output_file_error')}")
            print(json.dumps(result, indent=2))
        else:
            print(json.dumps(result, indent=2))
        
        return
    
    # Validate ticket_number for extract operations
    if not args.ticket_number:
        parser.error("ticket_number is required for extract operations (or use --update-case or --get-journal-entries)")
    
    # Extract templates
    if args.stream:
        # Streaming mode
        print(f"Extracting templates for ticket {args.ticket_number} (streaming)...\n")
        
        for event in client.extract_templates_stream(
            ticket_number=args.ticket_number,
            templates_file=args.templates_file,
            use_servicenow=not args.no_servicenow
        ):
            event_type = event.get('type', 'unknown')
            
            if event_type == 'status':
                print(f"📊 {event.get('message', '')}")
            elif event_type == 'summary':
                summary = event.get('data', {})
                print(f"\n📋 Summary:")
                print(f"   Commands: {summary.get('total_commands', 0)}")
            elif event_type == 'command':
                cmd = event.get('data', {})
                idx = event.get('index', 0)
                total = event.get('total', 0)
                print(f"\n📝 Command {idx}/{total}: {cmd.get('command', 'N/A')}")
                if 'success_rate' in cmd:
                    sr = cmd['success_rate']
                    print(f"   Success Rate: {sr.get('formatted', 'N/A')}")
            elif event_type == 'complete':
                result = event.get('result', {})
                print(f"\n✅ Extraction complete!")
                print(f"   Output file: {event.get('output_file', 'N/A')}")
                print(f"\n📄 Full result:")
                print(json.dumps(result, indent=2))
            elif event_type == 'error':
                print(f"\n❌ Error: {event.get('message', 'Unknown error')}")
                sys.exit(1)
    else:
        # JSON mode - return full template result
        result = client.extract_templates(
            ticket_number=args.ticket_number,
            templates_file=args.templates_file,
            output_file=args.output_file,
            use_servicenow=not args.no_servicenow
        )
        
        # Check for errors
        if isinstance(result, dict):
            if result.get('status') == 'error' or result.get('error'):
                print(f"❌ Error: {result.get('error', 'Unknown error')}")
                sys.exit(1)
        
        # Print full template result
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
