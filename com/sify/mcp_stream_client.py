#!/usr/bin/env python3
"""
MCP Stream Client for Ticket Template Extractor

Dedicated client for calling the /extract/stream SSE endpoint.

Usage:
    python -m com.sify.mcp_stream_client CS4539394M
    
    Or with custom server:
    python -m com.sify.mcp_stream_client CS4539394M --server-url http://172.16.26.125/sify-mcp-services
"""
import os
import sys
import json
import argparse
import requests
from typing import Optional, Dict, Any, Iterator, Callable
from datetime import datetime


class MCPStreamClient:
    """MCP Client specifically for SSE streaming endpoint"""
    
    def __init__(self, base_url: Optional[str] = None):
        """
        Initialize MCP Stream Client
        
        Args:
            base_url: MCP server URL (or set MCP_SERVER_URL env var)
                     Default: http://localhost:8050
        """
        self.base_url = (base_url or os.getenv('MCP_SERVER_URL', 'http://localhost:8050')).rstrip('/')
    
    def extract_stream(
        self,
        ticket_number: str,
        templates_file: Optional[str] = None,
        use_servicenow: bool = True,
        callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ) -> Iterator[Dict[str, Any]]:
        """
        Extract templates with SSE streaming
        
        Args:
            ticket_number: Ticket number to extract
            templates_file: Optional templates file path
            use_servicenow: Use ServiceNow API (default: True)
            callback: Optional callback function for each event
        
        Yields:
            Stream events as dictionaries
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
            
            for line in response.iter_lines(decode_unicode=True):
                if line:
                    if line.startswith('data: '):
                        data_str = line[6:]  # Remove 'data: ' prefix
                        try:
                            data = json.loads(data_str)
                            if callback:
                                callback(data)
                            yield data
                        except json.JSONDecodeError as e:
                            # Yield parse error as event
                            error_event = {
                                "type": "parse_error",
                                "message": f"Failed to parse SSE data: {str(e)}",
                                "raw_data": data_str[:200]
                            }
                            if callback:
                                callback(error_event)
                            yield error_event
        except requests.exceptions.Timeout:
            error_event = {
                "type": "error",
                "message": "Request timeout - server took too long to respond"
            }
            if callback:
                callback(error_event)
            yield error_event
        except requests.exceptions.ConnectionError:
            error_event = {
                "type": "error",
                "message": f"Connection error - could not connect to {self.base_url}"
            }
            if callback:
                callback(error_event)
            yield error_event
        except requests.exceptions.HTTPError as e:
            error_event = {
                "type": "error",
                "message": f"HTTP error {e.response.status_code}: {e.response.text[:200]}",
                "status_code": e.response.status_code
            }
            if callback:
                callback(error_event)
            yield error_event
        except requests.exceptions.RequestException as e:
            error_event = {
                "type": "error",
                "message": f"Request error: {str(e)}"
            }
            if callback:
                callback(error_event)
            yield error_event
    
    def extract_and_print(
        self,
        ticket_number: str,
        templates_file: Optional[str] = None,
        use_servicenow: bool = True,
        verbose: bool = False,
        save_to_file: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Extract templates and print formatted output
        
        Args:
            ticket_number: Ticket number to extract
            templates_file: Optional templates file path
            use_servicenow: Use ServiceNow API (default: True)
            verbose: Print detailed information
            save_to_file: Optional file path to save final result
        
        Returns:
            Final result dictionary or None if error
        """
        print(f"🚀 Starting extraction for ticket: {ticket_number}")
        print(f"📡 Server: {self.base_url}")
        print(f"🔗 Endpoint: {self.base_url}/extract/stream")
        print(f"⏰ Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        
        final_result = None
        commands_received = 0
        
        try:
            for event in self.extract_stream(
                ticket_number=ticket_number,
                templates_file=templates_file,
                use_servicenow=use_servicenow
            ):
                event_type = event.get('type', 'unknown')
                
                if event_type == 'status':
                    message = event.get('message', '')
                    print(f"📊 {message}")
                
                elif event_type == 'summary':
                    summary = event.get('data', {})
                    total_commands = summary.get('total_commands', 0)
                    print(f"\n📋 Summary:")
                    print(f"   Total Commands: {total_commands}")
                    print(f"   {'─' * 50}\n")
                
                elif event_type == 'command':
                    commands_received += 1
                    cmd = event.get('data', {})
                    idx = event.get('index', 0)
                    total = event.get('total', 0)
                    
                    print(f"📝 Command {idx}/{total}:")
                    print(f"   Template ID: {cmd.get('template_id', 'N/A')}")
                    print(f"   Command: {cmd.get('command', 'N/A')[:100]}...")
                    
                    if 'success_rate' in cmd and cmd['success_rate']:
                        sr = cmd['success_rate']
                        print(f"   Success Rate: {sr.get('formatted', 'N/A')}")
                    
                    if 'failure_status' in cmd:
                        print(f"   Failure Status: {cmd['failure_status']}")
                    
                    if verbose:
                        print(f"   Device: {cmd.get('device', 'N/A')}")
                        print(f"   Timestamp: {cmd.get('sys_created_on', 'N/A')}")
                        print(f"   Author: {cmd.get('sys_created_by', 'N/A')}")
                    
                    print()
                
                elif event_type == 'complete':
                    final_result = event.get('result', {})
                    output_file = event.get('output_file', 'N/A')
                    
                    print(f"\n{'═' * 60}")
                    print(f"✅ Extraction Complete!")
                    print(f"{'═' * 60}")
                    print(f"   Ticket Number: {event.get('Case_Number', ticket_number)}")
                    print(f"   Commands Extracted: {commands_received}")
                    print(f"   Output File: {output_file}")
                    print(f"   Completed at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    
                    if save_to_file:
                        try:
                            with open(save_to_file, 'w', encoding='utf-8') as f:
                                json.dump(final_result, f, indent=2, ensure_ascii=False)
                            print(f"💾 Result saved to: {save_to_file}\n")
                        except Exception as e:
                            print(f"⚠️  Warning: Failed to save to {save_to_file}: {e}\n")
                    
                    if verbose:
                        print("📄 Full Result:")
                        print(json.dumps(final_result, indent=2, ensure_ascii=False))
                
                elif event_type == 'error':
                    error_msg = event.get('message', 'Unknown error')
                    status_code = event.get('status_code')
                    print(f"\n❌ Error: {error_msg}")
                    if status_code:
                        print(f"   HTTP Status: {status_code}")
                    return None
                
                elif event_type == 'parse_error':
                    print(f"⚠️  Parse Error: {event.get('message', 'Unknown parse error')}")
                    if verbose:
                        print(f"   Raw Data: {event.get('raw_data', '')[:200]}")
        
        except KeyboardInterrupt:
            print("\n\n⚠️  Interrupted by user")
            return None
        except Exception as e:
            print(f"\n❌ Unexpected error: {str(e)}")
            if verbose:
                import traceback
                traceback.print_exc()
            return None
        
        return final_result


def main():
    parser = argparse.ArgumentParser(
        description='MCP Stream Client - Extract templates with SSE streaming',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  # Basic usage
  python mcp_stream_client.py CS4539394M
  
  # With custom server URL
  python mcp_stream_client.py CS4539394M --server-url http://172.16.26.125/sify-mcp-services
  
  # Verbose output with full result
  python mcp_stream_client.py CS4539394M --verbose
  
  # Save result to file
  python mcp_stream_client.py CS4539394M --save result.json
  
  # Don't use ServiceNow API (use local files)
  python mcp_stream_client.py CS4539394M --no-servicenow
        '''
    )
    
    parser.add_argument(
        'ticket_number',
        help='ServiceNow ticket number (e.g., CS4539394M)'
    )
    parser.add_argument(
        '--server-url',
        default=None,
        help='MCP server URL (or set MCP_SERVER_URL env var). Default: http://localhost:8050'
    )
    parser.add_argument(
        '--templates-file',
        help='Templates file path (optional)'
    )
    parser.add_argument(
        '--no-servicenow',
        action='store_true',
        help='Don\'t use ServiceNow API (use CSV/JSON files instead)'
    )
    parser.add_argument(
        '--verbose',
        '-v',
        action='store_true',
        help='Print verbose output including full result'
    )
    parser.add_argument(
        '--save',
        dest='save_file',
        help='Save final result to JSON file'
    )
    
    args = parser.parse_args()
    
    # Initialize client
    client = MCPStreamClient(base_url=args.server_url)
    
    # Extract with streaming
    result = client.extract_and_print(
        ticket_number=args.ticket_number,
        templates_file=args.templates_file,
        use_servicenow=not args.no_servicenow,
        verbose=args.verbose,
        save_to_file=args.save_file
    )
    
    # Exit with appropriate code
    if result is None:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()

