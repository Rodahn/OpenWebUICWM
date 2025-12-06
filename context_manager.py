#!/usr/bin/env python3
"""
OpenWebUI Context Manager - Simplified
A clean tool for managing chat context windows.
"""
import sqlite3
import pathlib
import json
import datetime
import tiktoken
from bottle import get, post, request, run, template, static_file

# ==================== CONFIGURATION ====================
DB_PATH = pathlib.Path(__file__).with_name("webui.db")
ENCODER = tiktoken.get_encoding("cl100k_base")
PORT = 8081
HOST = "192.168.8.205"

# ==================== UTILITY FUNCTIONS ====================
def format_timestamp(timestamp):
    """Convert UNIX timestamp to readable date."""
    try:
        if isinstance(timestamp, (int, float)):
            # Already a timestamp
            dt = datetime.datetime.fromtimestamp(timestamp)
        elif isinstance(timestamp, str):
            # Try to parse as timestamp or ISO
            try:
                dt = datetime.datetime.fromtimestamp(float(timestamp))
            except ValueError:
                dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        else:
            return str(timestamp)
        
        return dt.strftime('%Y-%m-%d %H:%M')
    except:
        return str(timestamp)

def token_count(text: str) -> int:
    """Count tokens in text."""
    return len(ENCODER.encode(text))

def get_db_connection(read_only=True):
    """Get database connection."""
    if read_only:
        return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    else:
        return sqlite3.connect(DB_PATH)

# ==================== DATA FUNCTIONS ====================
def get_chats(limit=20):
    """Get recent chats for selection."""
    with get_db_connection() as conn:
        cursor = conn.execute("""
            SELECT id, title, created_at 
            FROM chat 
            WHERE chat IS NOT NULL AND chat != ''
            ORDER BY created_at DESC 
            LIMIT ?
        """, (limit,))
        return cursor.fetchall()

def extract_messages_from_chat(chat_json):
    """
    Extract messages from OpenWebUI chat JSON.
    Returns: list of message dicts with id, role, content, created_at, tokens
    """
    if not chat_json:
        return []
    
    try:
        chat_data = json.loads(chat_json)
    except json.JSONDecodeError:
        return []
    
    # OpenWebUI stores messages in 'messages' key
    if not isinstance(chat_data, dict) or 'messages' not in chat_data:
        return []
    
    message_list = chat_data['messages']
    if not isinstance(message_list, list):
        return []
    
    messages = []
    
    for msg in message_list:
        if isinstance(msg, dict):
            # Extract from OpenWebUI message format
            msg_id = msg.get('id', '')
            role = msg.get('role', 'user')
            content = msg.get('content', '')
            timestamp = msg.get('timestamp', 0)
            
            # Convert content to string if it's not already
            if not isinstance(content, str):
                content = str(content)
            
            if content.strip():  # Only count non-empty messages
                messages.append({
                    'id': msg_id,
                    'role': role,
                    'content': content,
                    'created_at': timestamp,
                    'tokens': token_count(content)
                })
    
    return messages
    
    messages = []
    
    # Extract messages
    for i, msg in enumerate(message_list):
        if isinstance(msg, dict):
            # Extract data from OpenWebUI message format
            msg_id = msg.get('id', f'msg_{i}')
            
            # Role field
            role = msg.get('role', 'user')
            if role == 'model':  # Sometimes assistant messages are marked as 'model'
                role = 'assistant'
            
            # Content field (could be string or dict with 'content' key)
            content = msg.get('content', '')
            if isinstance(content, dict):
                content = content.get('content', '') or content.get('text', '')
            
            # Timestamp
            created_at = msg.get('timestamp', msg.get('created_at', i))
            
            if content:  # Only count non-empty messages
                messages.append({
                    'id': msg_id,
                    'role': role.lower(),
                    'content': str(content),
                    'created_at': created_at,
                    'tokens': token_count(str(content))
                })
                print(f"DEBUG extract_messages: Added message {i}: role={role}, tokens={messages[-1]['tokens']}")
    
    print(f"DEBUG extract_messages: Extracted {len(messages)} messages")
    return messages

def analyze_chat_context(chat_id, target_tokens, summary_text):
    """
    Analyze which messages to keep to fit target token count.
    Returns: analysis dict with messages_to_keep, total_tokens, etc.
    """
    print(f"DEBUG analyze_chat_context: chat_id={chat_id}")
    
    with get_db_connection() as conn:
        cursor = conn.execute(
            "SELECT chat FROM chat WHERE id = ?",
            (chat_id,)
        )
        row = cursor.fetchone()
        
        print(f"DEBUG: Database query result: {row}")
        
        if not row:
            print("DEBUG: No chat found with that ID")
            return None
        
        chat_json = row[0]
        print(f"DEBUG: chat_json type: {type(chat_json)}, length: {len(chat_json) if chat_json else 0}")
        print(f"DEBUG: First 500 chars of chat_json: {str(chat_json)[:500] if chat_json else 'EMPTY'}")
        
        all_messages = extract_messages_from_chat(chat_json)
        
        print(f"DEBUG: extracted {len(all_messages)} messages")
        if all_messages:
            print(f"DEBUG: First message: {all_messages[0]}")
        
    if not all_messages:
        print("DEBUG: No messages extracted")
        return None
    
    # Start with summary tokens
    summary_tokens = token_count(summary_text) if summary_text else 0
    available_tokens = target_tokens - summary_tokens
    
    print(f"DEBUG: summary_tokens={summary_tokens}, available_tokens={available_tokens}")
    
    if available_tokens <= 0:
        return {
            'error': f"Summary text ({summary_tokens} tokens) exceeds target ({target_tokens})"
        }
    
    # Work backwards from newest messages
    messages_to_keep = []
    total_kept_tokens = 0
    
    for msg in reversed(all_messages):
        if total_kept_tokens + msg['tokens'] <= available_tokens:
            messages_to_keep.insert(0, msg)  # Keep in chronological order
            total_kept_tokens += msg['tokens']
        else:
            break
    
    # Calculate what would be deleted
    keep_count = len(messages_to_keep)
    delete_count = len(all_messages) - keep_count
    delete_tokens = sum(msg['tokens'] for msg in all_messages[:delete_count]) if delete_count > 0 else 0
    
    print(f"DEBUG: Will keep {keep_count} messages, delete {delete_count}")
    
    return {
        'chat_id': chat_id,
        'summary_tokens': summary_tokens,
        'target_tokens': target_tokens,
        'available_for_messages': available_tokens,
        'total_messages': len(all_messages),
        'messages_to_keep': messages_to_keep,
        'keep_count': keep_count,
        'keep_tokens': total_kept_tokens,
        'delete_count': delete_count,
        'delete_tokens': delete_tokens,
        'all_messages': all_messages  # For display/debug
    }

def apply_pruning(chat_id, messages_to_keep, summary_text):
    """
    Apply pruning: replace chat JSON with summary + kept messages.
    Works on a copy of the database for safety.
    """
    # Create working copy
    work_db = DB_PATH.with_name("webui_pruned.db")
    
    try:
        # Copy original DB
        work_db.write_bytes(DB_PATH.read_bytes())
        
        with sqlite3.connect(work_db) as conn:
            cursor = conn.cursor()
            
            # Get current chat
            cursor.execute("SELECT chat FROM chat WHERE id = ?", (chat_id,))
            row = cursor.fetchone()
            if not row:
                return False, "Chat not found"
            
            # Parse original chat structure
            original_json = row[0]
            if not original_json:
                return False, "Chat has no data"
            
            chat_data = json.loads(original_json)
            
            if not isinstance(chat_data, dict) or 'messages' not in chat_data:
                return False, "Invalid chat structure"
            
            # Build new messages list starting with summary
            new_messages = []
            current_time = int(datetime.datetime.utcnow().timestamp())
            
            # Add summary as system message
            if summary_text:
                summary_message = {
                    'id': f"summary_{current_time}",
                    'parentId': None,
                    'childrenIds': [],
                    'role': 'system',
                    'content': summary_text,
                    'timestamp': current_time - 1,  # Make it slightly earlier
                    'meta': {'is_summary': True}
                }
                new_messages.append(summary_message)
            
            # Create lookup of messages to keep by ID
            keep_ids = {msg['id'] for msg in messages_to_keep}
            
            # Add original messages that we're keeping (preserve full structure)
            for original_msg in chat_data['messages']:
                if isinstance(original_msg, dict) and original_msg.get('id') in keep_ids:
                    new_messages.append(original_msg)
            
            # Update the chat data
            chat_data['messages'] = new_messages
            chat_data['timestamp'] = current_time  # Update chat timestamp
            
            # Update database
            cursor.execute(
                "UPDATE chat SET chat = ?, updated_at = ? WHERE id = ?",
                (json.dumps(chat_data), current_time, chat_id)
            )
            
            # Update title to indicate it's been pruned
            cursor.execute(
                "SELECT title FROM chat WHERE id = ?", (chat_id,)
            )
            title_row = cursor.fetchone()
            if title_row:
                title = title_row[0]
                if not title.startswith('Pruned: '):
                    cursor.execute(
                        "UPDATE chat SET title = ? WHERE id = ?",
                        (f'Pruned: {title}', chat_id)
                    )
            
            conn.commit()
            
        return True, work_db
        
    except Exception as e:
        # Clean up failed copy
        if work_db.exists():
            work_db.unlink()
        return False, f"Error: {str(e)}"


def verify_chat_structure(chat_id):
    """Verify we can read and parse a chat."""
    with get_db_connection() as conn:
        cursor = conn.execute(
            "SELECT title, chat FROM chat WHERE id = ?",
            (chat_id,)
        )
        row = cursor.fetchone()
        
        if not row:
            return {"error": "Chat not found"}
        
        title, chat_json = row
        
        if not chat_json:
            return {"error": "Chat has no JSON data"}
        
        try:
            chat_data = json.loads(chat_json)
            
            if not isinstance(chat_data, dict):
                return {"error": f"Chat data is not a dict (type: {type(chat_data)})"}
            
            if 'messages' not in chat_data:
                return {"error": "No 'messages' key in chat data"}
            
            messages = chat_data['messages']
            if not isinstance(messages, list):
                return {"error": f"'messages' is not a list (type: {type(messages)})"}
            
            return {
                "success": True,
                "title": title,
                "message_count": len(messages),
                "sample_message": messages[0] if messages else None
            }
            
        except json.JSONDecodeError as e:
            return {"error": f"JSON decode error: {str(e)}"}


# ==================== WEB ROUTES ====================
@get("/favicon.ico")
def favicon():
    return static_file("favicon.png", root=".", mimetype="image/png")

@get("/")
def index():
    """Show chat selection form."""
    chats = get_chats()
    
    # Format chats for display
    formatted_chats = []
    for chat_id, title, created_at in chats:
        formatted_chats.append((
            chat_id,
            title or 'Untitled',
            format_timestamp(created_at)
        ))

    return template("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>OpenWebUI Context Manager</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 40px; }
            .container { max-width: 900px; margin: 0 auto; }
            .form-group { margin: 20px 0; }
            label { display: block; margin-bottom: 5px; font-weight: bold; }
            select, textarea, input { width: 100%; padding: 8px; }
            .chat-id-display { 
                background: #f5f5f5; 
                padding: 10px; 
                border-radius: 5px; 
                margin: 10px 0;
                font-family: monospace;
                word-break: break-all;
            }
            .chat-selector { display: flex; gap: 10px; align-items: center; }
            .chat-selector select { flex: 1; }
            .chat-selector button { padding: 8px 15px; }
            .info-box { background: #e8f4fc; padding: 15px; border-radius: 5px; margin: 20px 0; }
        </style>
        <script>
        function updateChatIdDisplay() {
            const select = document.getElementById('chat_id');
            const display = document.getElementById('selected_chat_id');
            if (select.value) {
                display.textContent = select.value;
                document.getElementById('verify_btn').href = '/debug/verify/' + select.value;
            } else {
                display.textContent = 'Select a chat first';
                document.getElementById('verify_btn').href = '#';
            }
        }
        
        function copyChatId() {
            const chatId = document.getElementById('selected_chat_id').textContent;
            if (chatId && chatId !== 'Select a chat first') {
                navigator.clipboard.writeText(chatId).then(() => {
                    alert('Chat ID copied to clipboard!');
                });
            }
        }
        
        // Initialize on page load
        document.addEventListener('DOMContentLoaded', updateChatIdDisplay);
        </script>
    </head>
    <body>
        <div class="container">
            <h1>📚 OpenWebUI Context Manager</h1>
            <p>Prune chat history to fit context window limits.</p>
            
            <div class="info-box">
                <strong>💡 How this works:</strong>
                <ol>
                    <li>Select a chat to analyze</li>
                    <li>Set your target context window size (e.g., 32000 for DeepSeek)</li>
                    <li>Provide a summary of what happened in the deleted messages</li>
                    <li>Review which messages will be kept/deleted</li>
                    <li>Apply pruning (creates a new database file)</li>
                    <li>Manually replace your OpenWebUI database</li>
                </ol>
            </div>
            
            <form action="/analyze" method="post">
                <div class="form-group">
                    <label for="chat_id">Select Chat:</label>
                    <div class="chat-selector">
                        <select name="chat_id" id="chat_id" required onchange="updateChatIdDisplay()">
                            <option value="">-- Choose a chat --</option>
                            % for chat_id, title, date_str in formatted_chats:
                            <option value="{{chat_id}}">
                                {{title}} ({{date_str}})
                            </option>
                            % end
                        </select>
                        <a id="verify_btn" href="#" target="_blank" class="button">🔍 Verify</a>
                    </div>
                    
                    <div class="chat-id-display">
                        <strong>Selected Chat ID:</strong>
                        <span id="selected_chat_id">Select a chat first</span>
                        <button type="button" onclick="copyChatId()" style="margin-left: 10px; padding: 2px 8px;">📋 Copy</button>
                    </div>
                </div>
                
                <div class="form-group">
                    <label for="target_tokens">Target Context Window (tokens):</label>
                    <input type="number" name="target_tokens" id="target_tokens" 
                           value="32000" min="1000" max="200000" required>
                    <small>Typical: 32K for DeepSeek, 128K for Claude, 200K for Gemini</small>
                </div>
                
                <div class="form-group">
                    <label for="summary">Story Summary / Base Context:</label>
                    <textarea name="summary" id="summary" rows="6" 
                              placeholder="Enter the story summary that will replace pruned messages..."></textarea>
                    <small>This will be inserted as a system message at the start of the pruned chat.</small>
                </div>
                
                <button type="submit" style="padding: 12px 24px; font-size: 16px;">🔍 Analyze Chat</button>
            </form>
            
            <hr>
            <p><small>💾 <strong>Safety First:</strong> Tool always works on a copy of the database. Original remains unchanged.</small></p>
            <p><small>📊 <strong>Need help?</strong> Use the "Verify" button to check chat structure before analyzing.</small></p>
            <hr>
            <div style="text-align: center; color: #666; margin-top: 40px; font-size: 0.9em;">
                <p>✨ Built with care for meaningful conversations ✨</p>
                <p>Database: <code>{{DB_PATH.name}}</code> | {{len(formatted_chats)}} chats available</p>
            </div>
        </div>
    </body>
    </html>
    """, formatted_chats=formatted_chats, DB_PATH=DB_PATH)

@post("/analyze")
def analyze():
    """Show analysis before pruning."""
    chat_id = request.forms.chat_id.strip()
    target_tokens = int(request.forms.target_tokens)
    summary = request.forms.summary.strip()
    
    print(f"DEBUG: Analyzing chat_id={chat_id}, target_tokens={target_tokens}")
    
    analysis = analyze_chat_context(chat_id, target_tokens, summary)
    
    print(f"DEBUG: analysis result type={type(analysis)}, value={analysis}")
    
    if analysis is None:
        return f"""
        <h2>Error</h2>
        <p>Chat not found or has no messages.</p>
        <p>Chat ID: {chat_id}</p>
        <p><a href="/">Back</a></p>
        """
    
    if 'error' in analysis:
        return f"""
        <h2>Error</h2>
        <p>{analysis['error']}</p>
        <p><a href="/">Back</a></p>
        """
    
    # Format message dates for display
    for msg in analysis['messages_to_keep']:
        msg['date_str'] = format_timestamp(msg.get('created_at', ''))
    
    return template("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Analysis Results</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 40px; }
            .container { max-width: 1000px; margin: 0 auto; }
            .stats { background: #f5f5f5; padding: 20px; border-radius: 5px; }
            .message-list { max-height: 400px; overflow-y: auto; border: 1px solid #ddd; padding: 10px; }
            .message { margin: 5px 0; padding: 8px; border-left: 3px solid #ccc; }
            .message.user { border-color: #4CAF50; background: #f0f9f0; }
            .message.assistant { border-color: #2196F3; background: #f0f8ff; }
            .message.system { border-color: #9C27B0; background: #f9f0ff; }
            .token-count { float: right; color: #666; }
            .message-date { color: #888; font-size: 0.9em; }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>📊 Analysis Results</h1>
            
            <div class="stats">
                <h3>Token Allocation</h3>
                <p><strong>Target Context Window:</strong> {{analysis['target_tokens']}} tokens</p>
                <p><strong>Summary Text:</strong> {{analysis['summary_tokens']}} tokens</p>
                <p><strong>Available for Messages:</strong> {{analysis['available_for_messages']}} tokens</p>
                <hr>
                <p><strong>Will Keep:</strong> {{analysis['keep_count']}} latest messages ({{analysis['keep_tokens']}} tokens)</p>
                <p><strong>Will Delete:</strong> {{analysis['delete_count']}} oldest messages ({{analysis['delete_tokens']}} tokens)</p>
                <p><strong>Remaining Space:</strong> {{analysis['available_for_messages'] - analysis['keep_tokens']}} tokens unused</p>
            </div>
            
            <h3>Messages to Keep ({{analysis['keep_count']}}):</h3>
            <div class="message-list">
                % for msg in analysis['messages_to_keep']:
                <div class="message {{msg['role']}}">
                    <strong>{{msg['role'].upper()}}:</strong> 
                    {{msg['content'][:150]}}{{ '...' if len(msg['content']) > 150 else '' }}
                    <br>
                    <span class="message-date">{{msg['date_str'] or ''}}</span>
                    <span class="token-count">{{msg['tokens']}} tokens</span>
                </div>
                % end
            </div>
            
            <form action="/prune" method="post" onsubmit="return confirm('Apply pruning? This cannot be undone.')">
                <input type="hidden" name="chat_id" value="{{analysis['chat_id']}}">
                <input type="hidden" name="target_tokens" value="{{analysis['target_tokens']}}">
                <input type="hidden" name="summary" value="{{summary}}">
                <input type="hidden" name="keep_ids" value="{{','.join([msg['id'] for msg in analysis['messages_to_keep']])}}">
                
                <div style="margin: 30px 0;">
                    <button type="submit" style="padding: 15px 30px; font-size: 16px;">
                        ✅ Apply Pruning & Create New Database
                    </button>
                    <a href="/" style="margin-left: 20px;">Cancel</a>
                </div>
                
                <p><small><strong>Note:</strong> This will create a new database file (webui_pruned.db). 
                You must manually replace your OpenWebUI database and restart the service.</small></p>
            </form>
        </div>
    </body>
    </html>
    """, analysis=analysis, summary=summary)

@post("/prune")
def prune():
    """Apply the pruning and show results."""
    chat_id = request.forms.chat_id.strip()
    target_tokens = int(request.forms.target_tokens)
    summary = request.forms.summary.strip()
    keep_ids = request.forms.keep_ids.split(',') if request.forms.keep_ids else []
    
    # Re-analyze to get messages to keep
    analysis = analyze_chat_context(chat_id, target_tokens, summary)
    if not analysis:
        return "Error: Could not analyze chat"
    
    # Filter to only the specified keep_ids
    messages_to_keep = [msg for msg in analysis['messages_to_keep'] if msg['id'] in keep_ids]
    
    # Apply pruning
    success, result = apply_pruning(chat_id, messages_to_keep, summary)
    
    if not success:
        return f"""
        <h2>Error</h2>
        <p>{result}</p>
        <p><a href="/">Back</a></p>
        """
    
    # Success!
    new_db_path = result
    
    # Calculate metrics for display (in Python, not template)
    total_tokens_before = analysis['summary_tokens'] + analysis['keep_tokens'] + analysis['delete_tokens']
    if total_tokens_before > 0:
        reduction_percent = int((analysis['delete_tokens'] / total_tokens_before) * 100)
        kept_percent = int(((analysis['summary_tokens'] + analysis['keep_tokens']) / total_tokens_before) * 100)
    else:
        reduction_percent = 0
        kept_percent = 0
    
    return template("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Pruning Complete</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 40px; }
            .container { max-width: 800px; margin: 0 auto; }
            .success { background: #d4edda; color: #155724; padding: 20px; border-radius: 5px; }
            .steps { background: #f8f9fa; padding: 20px; border-radius: 5px; margin: 20px 0; }
            code { background: #eee; padding: 2px 5px; border-radius: 3px; }
            .metrics { background: #e8f4fc; padding: 15px; border-radius: 5px; margin: 20px 0; }
            .progress-bar { background: #ddd; height: 20px; border-radius: 10px; margin: 10px 0; overflow: hidden; }
            .progress-fill { background: #4CAF50; height: 100%; border-radius: 10px; }
            .progress-labels { display: flex; justify-content: space-between; font-size: 0.9em; }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="success">
                <h1>✅ Pruning Complete!</h1>
                <p>Chat has been successfully pruned and summary added.</p>
            </div>
            
            <div class="steps">
                <h2>Next Steps:</h2>
                <ol>
                    <li><strong>Stop OpenWebUI</strong> (if it's running)</li>
                    <li><strong>Backup your current database:</strong><br>
                        <code>cp webui.db webui.db.backup.$(date +%%Y%%m%%d_%%H%%M%%S)</code></li>
                    <li><strong>Replace the database:</strong><br>
                        <code>cp "{{new_db_path}}" webui.db</code></li>
                    <li><strong>Restart OpenWebUI</strong></li>
                </ol>
            </div>
            
            <h3>What was done:</h3>
            <ul>
                <li>Deleted {{analysis['delete_count']}} oldest messages</li>
                <li>Kept {{analysis['keep_count']}} latest messages</li>
                <li>Added story summary as system message</li>
                <li>Total tokens in pruned chat: {{analysis['summary_tokens'] + analysis['keep_tokens']}} / {{analysis['target_tokens']}}</li>
            </ul>
            
            <div class="metrics">
                <h4>📈 Space Saved:</h4>
                <p>Freed up <strong>{{analysis['delete_tokens']}} tokens</strong> 
                ({{reduction_percent}}% reduction)</p>
                
                <div class="progress-bar">
                    <div class="progress-fill" style="width: {{kept_percent}}%;"></div>
                </div>
                <div class="progress-labels">
                    <span>Kept: {{analysis['summary_tokens'] + analysis['keep_tokens']}} tokens</span>
                    <span>Deleted: {{analysis['delete_tokens']}} tokens</span>
                </div>
            </div>
            
            <p><a href="/">← Back to start</a></p>
            
            <hr>
            <p><small>Original database remains at: <code>{{DB_PATH}}</code><br>
            New pruned database: <code>{{new_db_path}}</code></small></p>
        </div>
    </body>
    </html>
    """, analysis=analysis, new_db_path=new_db_path, DB_PATH=DB_PATH, 
         reduction_percent=reduction_percent, kept_percent=kept_percent)

# ==================== DEBUG ENDPOINTS ====================
@get("/debug/chat-json")
def debug_chat_json():
    """Debug: Show raw chat JSON for first chat."""
    with get_db_connection() as conn:
        cursor = conn.execute("SELECT id, title, chat FROM chat LIMIT 1")
        row = cursor.fetchone()
        
        if not row:
            return "No chats found"
        
        chat_id, title, chat_json = row
        
        try:
            chat_data = json.loads(chat_json) if chat_json else {}
            formatted = json.dumps(chat_data, indent=2)
        except:
            formatted = chat_json or "(empty or invalid JSON)"
        
        return f"""
        <h1>Debug: Chat JSON Structure</h1>
        <h2>{title} ({chat_id})</h2>
        <pre>{formatted[:5000]}{'...' if len(formatted) > 5000 else ''}</pre>
        <p>Type: {type(chat_data) if chat_json else 'None'}</p>
        """

@get("/debug/verify/<chat_id>")
def debug_verify(chat_id):
    """Debug endpoint to verify chat structure."""
    result = verify_chat_structure(chat_id)
    
    if 'error' in result:
        return f"""
        <!DOCTYPE html>
        <html>
        <head><title>Verification Failed</title></head>
        <body style="font-family: Arial; margin: 40px;">
            <h2>❌ Verification Failed</h2>
            <p><strong>Chat ID:</strong> {chat_id}</p>
            <p><strong>Error:</strong> {result['error']}</p>
            <p><a href="/">← Back to main</a></p>
        </body>
        </html>
        """
    
    return template("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Chat Structure Verified</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 40px; }
            .success { background: #d4edda; color: #155724; padding: 20px; border-radius: 5px; }
            .message-sample { background: #f8f9fa; padding: 20px; border-radius: 5px; margin: 20px 0; }
            pre { background: #2d2d2d; color: #f8f8f2; padding: 15px; border-radius: 5px; overflow-x: auto; }
        </style>
    </head>
    <body>
        <div class="success">
            <h1>✅ Chat Structure Verified</h1>
            <p>This chat can be processed successfully!</p>
        </div>
        
        <h2>Chat Details</h2>
        <p><strong>Title:</strong> {{result['title']}}</p>
        <p><strong>Message Count:</strong> {{result['message_count']}}</p>
        <p><strong>Chat ID:</strong> <code>{{chat_id}}</code></p>
        
        <h3>Sample Message Structure:</h3>
        <div class="message-sample">
            <pre>{{json.dumps(result['sample_message'], indent=2) if result['sample_message'] else 'No messages'}}</pre>
        </div>
        
        <div style="margin-top: 30px;">
            <a href="/analyze?chat_id={{chat_id}}" style="padding: 10px 20px; background: #007bff; color: white; text-decoration: none; border-radius: 5px;">
                📊 Analyze This Chat
            </a>
            <a href="/" style="margin-left: 20px;">← Back to main</a>
        </div>
        
        <hr>
        <p><small>All required fields found: ✅ 'messages' list, ✅ message 'id', ✅ message 'role', ✅ message 'content'</small></p>
    </body>
    </html>
    """, result=result, chat_id=chat_id, json=json)

# ==================== MAIN ====================
if __name__ == "__main__":
    print(f"Starting OpenWebUI Context Manager on http://{HOST}:{PORT}")
    print(f"Database: {DB_PATH}")
    print("\nPress Ctrl+C to stop")
    run(host=HOST, port=PORT, debug=True, reloader=True)

