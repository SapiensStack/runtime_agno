# Agno 内置 Tools 一览

> 基于 agno SDK 源码整理（`agno/tools/` 目录，含子目录 mcp/、google/、models/）
> 更新时间：2026-05-19（v2：补充 MCP、Google、Models 子目录漏扫的 15 个 Tool）
> agno 版本：已安装于 mamba `agno` 环境

---

## 使用方式

```python
from agno.tools.duckduckgo import DuckDuckGoTools
from agno.tools.github import GithubTools

agent = Agent(
    tools=[DuckDuckGoTools(), GithubTools(access_token="...")],
)
```

---

## 分类索引

| 分类 | Tools |
|------|-------|
| 🔍 搜索 | DuckDuckGoTools, BraveSearchTools, BaiduSearchTools, TavilyTools, ExaTools, SerpApiTools, SerperTools, PerplexitySearch, Searxng, LinkupTools, SeltzTools, ValyuTools |
| 🌐 网页抓取 | WebsiteTools, TrafilaturaTools, FirecrawlTools, Crawl4aiTools, SpiderTools, JinaReaderTools, Newspaper4kTools, NewspaperTools, BrightDataTools, ScrapeGraphTools, AgentQLTools, WebTools, WebBrowserTools, LLMsTxtTools, OxylabsTools, BrowserbaseTools |
| 📁 文件系统 | FileTools, FileGenerationTools, LocalFileSystemTools, CodingTools |
| 💻 代码执行 | PythonTools, ShellTools, E2BTools, DaytonaTools |
| 🗄️ 数据库 | PostgresTools, SQLTools, DuckDbTools, RedshiftTools, Neo4jTools |
| 📊 数据处理 | PandasTools, CsvTools, VisualizationTools |
| 💰 金融 | YFinanceTools, OpenBBTools, FinancialDatasetsTools |
| 🤖 AI 生成 | DalleTools, OpenAITools, FalTools, ReplicateTools, ModelsLabTools, NanoBananaTools, LumaLabTools, AzureOpenAITools, GeminiTools, GroqTools, NebiusTools, MorphTools |
| 🔌 MCP | MCPTools, MultiMCPTools |
| 🔊 语音/音频 | ElevenLabsTools, CartesiaTools, DesiVocalTools, MLXTranscribeTools |
| 🎬 视频 | MoviePyVideoTools, YouTubeTools |
| 💬 通讯/IM | SlackTools, TelegramTools, DiscordTools, WhatsAppTools, WebexTools, TwilioTools |
| 📧 邮件 | EmailTools, AWSSESTool, ResendTools, GmailTools |
| 📅 日程/任务 | CalComTools, GoogleCalendarTools, TodoistTools, ClickUpTools, SchedulerTools |
| 🔧 开发协作 | GithubTools, GitlabTools, BitbucketTools, JiraTools, LinearTools, ConfluenceTools, TrelloTools, NotionTools |
| ☁️ 云服务 | AWSLambdaTools, DockerTools, ZoomTools, SalesforceTools, ShopifyTools |
| 🌍 其他服务 | HackerNewsTools, RedditTools, WikipediaTools, SpotifyTools, XTools, ArxivTools, PubmedTools, OpenWeatherTools, UnsplashTools, GiphyTools, BrandfetchTools, ZendeskTools |
| 🔵 Google 套件 | GmailTools, GoogleCalendarTools, GoogleDriveTools, GoogleSheetsTools, GoogleSlidesTools, GoogleBigQueryTools, GoogleMapTools |
| 🧩 特殊工具 | CalculatorTools, SleepTools, ApifyTools, CustomApiTools, Mem0Tools, ZepTools, EvmTools |

---

## 详细说明

### 🔍 搜索类

#### `DuckDuckGoTools`
- **导入**：`from agno.tools.duckduckgo import DuckDuckGoTools`
- **说明**：基于 DuckDuckGo 的免费网页搜索，无需 API Key，WebSearchTools 的快捷封装
- **方法**：`web_search`, `search_news`
- **依赖**：`ddgs`

#### `BraveSearchTools`
- **导入**：`from agno.tools.bravesearch import BraveSearchTools`
- **说明**：Brave 搜索引擎，注重隐私
- **方法**：`brave_search`
- **依赖**：需要 `BRAVE_API_KEY`

#### `BaiduSearchTools`
- **导入**：`from agno.tools.baidusearch import BaiduSearchTools`
- **说明**：百度搜索
- **方法**：`baidu_search`

#### `TavilyTools`
- **导入**：`from agno.tools.tavily import TavilyTools`
- **说明**：专为 AI agent 设计的搜索 API，结果质量高
- **方法**：`web_search_using_tavily`, `web_search_with_tavily`, `extract_url_content`
- **依赖**：需要 `TAVILY_API_KEY`

#### `ExaTools`
- **导入**：`from agno.tools.exa import ExaTools`
- **说明**：面向 AI 的高质量网页搜索 + 内容提取
- **方法**：`search_exa`, `get_contents`, `find_similar`, `exa_answer`, `research`
- **依赖**：需要 `EXA_API_KEY`

#### `SerpApiTools`
- **导入**：`from agno.tools.serpapi import SerpApiTools`
- **说明**：Google/YouTube 搜索结果抓取
- **方法**：`search_google`, `search_youtube`
- **依赖**：需要 `SERPAPI_API_KEY`

#### `SerperTools`
- **导入**：`from agno.tools.serper import SerperTools`
- **说明**：Google 搜索 API，支持普通搜索、新闻、学术
- **方法**：`search_web`, `search_news`, `search_scholar`, `scrape_webpage`
- **依赖**：需要 `SERPER_API_KEY`

#### `PerplexitySearch`
- **导入**：`from agno.tools.perplexity import PerplexitySearch`
- **说明**：Perplexity AI 搜索
- **方法**：`search`
- **依赖**：需要 `PERPLEXITY_API_KEY`

#### `Searxng`
- **导入**：`from agno.tools.searxng import Searxng`
- **说明**：自托管元搜索引擎，支持多类型搜索
- **方法**：`search_web`, `image_search`, `news_search`, `video_search`, `music_search`, `science_search`, `it_search`, `map_search`
- **依赖**：需自建 SearxNG 实例

#### `LinkupTools`
- **导入**：`from agno.tools.linkup import LinkupTools`
- **方法**：`web_search_with_linkup`
- **依赖**：需要 `LINKUP_API_KEY`

#### `SeltzTools`
- **导入**：`from agno.tools.seltz import SeltzTools`
- **说明**：Seltz AI 搜索 API
- **方法**：`search_seltz`

#### `ValyuTools`
- **导入**：`from agno.tools.valyu import ValyuTools`
- **说明**：学术 + 网页搜索，支持论文内部搜索
- **方法**：`search_academic_sources`, `search_web`, `search_within_paper`

---

### 🌐 网页抓取类

#### `WebsiteTools`
- **导入**：`from agno.tools.website import WebsiteTools`
- **说明**：抓取 URL 内容并加入知识库
- **方法**：`add_website_to_knowledge`, `read_url`

#### `TrafilaturaTools`
- **导入**：`from agno.tools.trafilatura import TrafilaturaTools`
- **说明**：高质量网页正文提取
- **方法**：`extract_text`, `extract_metadata_only`, `crawl_website`, `html_to_text`, `extract_batch`
- **依赖**：`trafilatura`

#### `FirecrawlTools`
- **导入**：`from agno.tools.firecrawl import FirecrawlTools`
- **说明**：网页爬取 + 结构化提取，转 Markdown
- **方法**：`scrape_website`, `crawl_website`, `map_website`, `search_web`
- **依赖**：需要 `FIRECRAWL_API_KEY`

#### `Crawl4aiTools`
- **导入**：`from agno.tools.crawl4ai import Crawl4aiTools`
- **方法**：`crawl`
- **依赖**：`crawl4ai`

#### `SpiderTools`
- **导入**：`from agno.tools.spider import SpiderTools`
- **说明**：网页搜索、抓取、爬取三合一
- **方法**：`search_web`, `scrape`, `crawl`

#### `JinaReaderTools`
- **导入**：`from agno.tools.jina import JinaReaderTools`
- **说明**：通过 Jina Reader 解析 URL / 搜索
- **方法**：`read_url`, `search_query`

#### `Newspaper4kTools`
- **导入**：`from agno.tools.newspaper4k import Newspaper4kTools`
- **说明**：新闻文章解析
- **方法**：`get_article_data`, `read_article`
- **依赖**：`newspaper4k`

#### `NewspaperTools`
- **导入**：`from agno.tools.newspaper import NewspaperTools`
- **说明**：从 URL 提取文章正文（旧版 newspaper3k）
- **方法**：`get_article_text`

#### `BrightDataTools`
- **导入**：`from agno.tools.brightdata import BrightDataTools`
- **说明**：BrightData 代理爬取、截图、搜索引擎、数据集
- **方法**：`scrape_as_markdown`, `get_screenshot`, `search_engine`, `web_data_feed`
- **依赖**：需要 `BRIGHTDATA_API_KEY`

#### `ScrapeGraphTools`
- **导入**：`from agno.tools.scrapegraph import ScrapeGraphTools`
- **说明**：AI 驱动的智能爬取
- **方法**：`smartscraper`, `markdownify`, `searchscraper`, `crawl`, `scrape`

#### `AgentQLTools`
- **导入**：`from agno.tools.agentql import AgentQLTools`
- **方法**：`scrape_website`, `custom_scrape_website`
- **依赖**：需要 `AGENTQL_API_KEY`

#### `BrowserbaseTools`
- **导入**：`from agno.tools.browserbase import BrowserbaseTools`
- **说明**：云端浏览器自动化
- **方法**：`navigate_to`, `screenshot`, `get_page_content`, `close_session`

#### `OxylabsTools`
- **导入**：`from agno.tools.oxylabs import OxylabsTools`
- **说明**：代理搜索 Google / Amazon
- **方法**：`search_google`, `get_amazon_product`, `search_amazon_products`, `scrape_website`

#### `WebTools`
- **导入**：`from agno.tools.webtools import WebTools`
- **方法**：`expand_url`（展开短链接）

#### `WebBrowserTools`
- **导入**：`from agno.tools.webbrowser import WebBrowserTools`
- **方法**：`open_page`（在本地浏览器打开 URL）

#### `LLMsTxtTools`
- **导入**：`from agno.tools.llms_txt import LLMsTxtTools`
- **说明**：读取网站的 llms.txt 索引文件
- **方法**：`get_llms_txt_index`, `read_llms_txt_url`, `read_llms_txt_and_load_knowledge`

---

### 📁 文件系统类

#### `FileTools`
- **导入**：`from agno.tools.file import FileTools`
- **说明**：本地目录读写，沙盒模式防止路径穿越
- **方法**：`save_file`, `read_file`, `read_file_chunk`, `replace_file_chunk`, `delete_file`, `list_files`, `search_files`

#### `FileGenerationTools`
- **导入**：`from agno.tools.file_generation import FileGenerationTools`
- **说明**：生成 JSON / CSV / PDF / 文本文件
- **方法**：`generate_json_file`, `generate_csv_file`, `generate_pdf_file`, `generate_text_file`

#### `LocalFileSystemTools`
- **导入**：`from agno.tools.local_file_system import LocalFileSystemTools`
- **方法**：`write_file`, `read_file`

#### `CodingTools`
- **导入**：`from agno.tools.coding import CodingTools`
- **说明**：为编程 agent 设计的极简工具集（读/写/编辑文件 + shell）
- **方法**：`read_file`, `edit_file`, `write_file`, `run_shell`, `grep`, `find`, `ls`

---

### 💻 代码执行类

#### `PythonTools`
- **导入**：`from agno.tools.python import PythonTools`
- **说明**：在本地执行 Python 代码
- **方法**：`save_to_file_and_run`, `run_python_code`, `run_python_file_return_variable`, `read_file`, `list_files`, `pip_install_package`, `uv_pip_install_package`
- **⚠️ 注意**：直接执行本地代码，有安全风险

#### `ShellTools`
- **导入**：`from agno.tools.shell import ShellTools`
- **方法**：`run_shell_command`
- **⚠️ 注意**：执行 Shell 命令，有安全风险

#### `E2BTools`
- **导入**：`from agno.tools.e2b import E2BTools`
- **说明**：在隔离沙盒（E2B）中安全执行代码
- **方法**：`run_python_code`, `run_command`, `stream_command`, `run_background_command`, `upload_file`, `download_file_from_sandbox`, `download_png_result`, `download_chart_data`
- **依赖**：需要 `E2B_API_KEY`

#### `DaytonaTools`
- **导入**：`from agno.tools.daytona import DaytonaTools`
- **说明**：Daytona 云端开发环境中执行代码
- **方法**：`run_code`, `run_shell_command`, `create_file`, `read_file`, `list_files`, `delete_file`, `change_directory`

---

### 🗄️ 数据库类

#### `PostgresTools`
- **导入**：`from agno.tools.postgres import PostgresTools`
- **说明**：PostgreSQL 数据库操作
- **方法**：`show_tables`, `describe_table`, `summarize_table`, `inspect_query`, `run_query`, `export_table_to_path`

#### `SQLTools`
- **导入**：`from agno.tools.sql import SQLTools`
- **说明**：通用 SQL 工具（SQLAlchemy）
- **方法**：`list_tables`, `describe_table`, `run_sql_query`, `run_sql`

#### `DuckDbTools`
- **导入**：`from agno.tools.duckdb import DuckDbTools`
- **说明**：DuckDB 本地分析数据库
- **方法**：`show_tables`, `describe_table`, `run_query`, `inspect_query`, `summarize_table`, `create_table_from_path`
- **依赖**：`duckdb`

#### `RedshiftTools`
- **导入**：`from agno.tools.redshift import RedshiftTools`
- **说明**：Amazon Redshift 数据仓库操作
- **方法**：`show_tables`, `describe_table`, `summarize_table`, `inspect_query`, `run_query`, `export_table_to_path`

#### `Neo4jTools`
- **导入**：`from agno.tools.neo4j import Neo4jTools`
- **说明**：Neo4j 图数据库操作
- **方法**：`list_labels`, `list_relationship_types`, `get_schema`, `run_cypher_query`

---

### 📊 数据处理类

#### `PandasTools`
- **导入**：`from agno.tools.pandas import PandasTools`
- **方法**：`create_pandas_dataframe`, `run_dataframe_operation`
- **依赖**：`pandas`

#### `CsvTools`
- **导入**：`from agno.tools.csv_toolkit import CsvTools`
- **方法**：`list_csv_files`, `read_csv_file`, `get_columns`, `query_csv_file`

#### `VisualizationTools`
- **导入**：`from agno.tools.visualization import VisualizationTools`
- **说明**：生成图表（柱状图、折线图、饼图等）
- **方法**：`create_bar_chart`, `create_line_chart`, `create_pie_chart`, `create_scatter_plot`, `create_histogram`

---

### 💰 金融类

#### `YFinanceTools`
- **导入**：`from agno.tools.yfinance import YFinanceTools`
- **说明**：Yahoo Finance 股票/财务数据，免费无需 API Key
- **方法**：`get_current_stock_price`, `get_company_info`, `get_historical_stock_prices`, `get_stock_fundamentals`, `get_income_statements`, `get_key_financial_ratios`, `get_analyst_recommendations`, `get_company_news`
- **依赖**：`yfinance`

#### `OpenBBTools`
- **导入**：`from agno.tools.openbb import OpenBBTools`
- **说明**：OpenBB 金融数据平台
- **方法**：`get_stock_price`, `search_company_symbol`, `get_price_targets`, `get_company_news`, `get_company_profile`

#### `FinancialDatasetsTools`
- **导入**：`from agno.tools.financial_datasets import FinancialDatasetsTools`
- **说明**：财务报表、加密货币价格、内部交易等
- **方法**：`get_income_statements`, `get_balance_sheets`, `get_cash_flow_statements`, `get_company_info`, `get_crypto_prices`, `get_earnings`, `get_financial_metrics`, `get_insider_trades`

---

### 🤖 AI 生成类

#### `DalleTools`
- **导入**：`from agno.tools.dalle import DalleTools`
- **说明**：DALL-E 图片生成
- **方法**：`create_image`
- **依赖**：`openai`，需要 `OPENAI_API_KEY`

#### `OpenAITools`
- **导入**：`from agno.tools.openai import OpenAITools`
- **说明**：OpenAI API 工具集（转写、图片生成、TTS）
- **方法**：`transcribe_audio`, `generate_image`, `generate_speech`

#### `FalTools`
- **导入**：`from agno.tools.fal import FalTools`
- **说明**：fal.ai 媒体生成（图片、视频等）
- **方法**：`generate_media`, `image_to_image`
- **依赖**：需要 `FAL_KEY`

#### `ReplicateTools`
- **导入**：`from agno.tools.replicate import ReplicateTools`
- **说明**：Replicate 平台模型调用
- **方法**：`generate_media`
- **依赖**：需要 `REPLICATE_API_TOKEN`

#### `ModelsLabTools`
- **导入**：`from agno.tools.models_labs import ModelsLabTools`
- **方法**：`generate_media`

#### `NanoBananaTools`
- **导入**：`from agno.tools.nano_banana import NanoBananaTools`
- **方法**：`create_image`

#### `LumaLabTools`
- **导入**：`from agno.tools.lumalab import LumaLabTools`
- **说明**：Luma AI 视频生成
- **方法**：`image_to_video`, `generate_video`

---

### 🔊 语音/音频类

#### `ElevenLabsTools`
- **导入**：`from agno.tools.eleven_labs import ElevenLabsTools`
- **说明**：ElevenLabs TTS + 音效生成
- **方法**：`get_voices`, `text_to_speech`, `generate_sound_effect`
- **依赖**：需要 `ELEVEN_LABS_API_KEY`

#### `CartesiaTools`
- **导入**：`from agno.tools.cartesia import CartesiaTools`
- **方法**：`list_voices`, `localize_voice`, `text_to_speech`
- **依赖**：需要 `CARTESIA_API_KEY`

#### `DesiVocalTools`
- **导入**：`from agno.tools.desi_vocal import DesiVocalTools`
- **方法**：`get_voices`, `text_to_speech`

#### `MLXTranscribeTools`
- **导入**：`from agno.tools.mlx_transcribe import MLXTranscribeTools`
- **说明**：基于 MLX 的本地音频转写（Apple Silicon）
- **方法**：`transcribe`, `read_files`

---

### 🎬 视频类

#### `MoviePyVideoTools`
- **导入**：`from agno.tools.moviepy_video import MoviePyVideoTools`
- **说明**：视频处理、音频提取、字幕嵌入
- **方法**：`extract_audio`, `create_srt`, `embed_captions`, `parse_srt`
- **依赖**：`moviepy`

#### `YouTubeTools`
- **导入**：`from agno.tools.youtube import YouTubeTools`
- **说明**：获取 YouTube 视频数据、字幕
- **方法**：`get_youtube_video_data`, `get_youtube_video_captions`, `get_video_timestamps`

---

### 💬 通讯/IM 类

#### `SlackTools`
- **导入**：`from agno.tools.slack import SlackTools`
- **方法**：`send_message`, `send_message_thread`, `list_channels`, `get_channel_history`, `upload_file`, `download_file`, `search_messages`
- **依赖**：需要 `SLACK_TOKEN`

#### `TelegramTools`
- **导入**：`from agno.tools.telegram import TelegramTools`
- **方法**：`send_message`, `send_photo`, `send_document`, `send_video`, `send_audio`, `send_animation`, `send_sticker`, `edit_message`
- **依赖**：需要 Telegram Bot Token

#### `DiscordTools`
- **导入**：`from agno.tools.discord import DiscordTools`
- **方法**：`send_message`, `get_channel_info`, `list_channels`, `get_channel_messages`, `delete_message`
- **依赖**：需要 `DISCORD_BOT_TOKEN`

#### `WhatsAppTools`
- **导入**：`from agno.tools.whatsapp import WhatsAppTools`
- **方法**：`send_text_message`, `send_template_message`, `send_reply_buttons`, `send_list_message`, `send_image`, `send_document`, `send_location`, `send_reaction`

#### `WebexTools`
- **导入**：`from agno.tools.webex import WebexTools`
- **方法**：`send_message`, `list_rooms`

#### `TwilioTools`
- **导入**：`from agno.tools.twilio import TwilioTools`
- **方法**：`validate_phone_number`, `send_sms`, `get_call_details`, `list_messages`
- **依赖**：需要 `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`

---

### 📧 邮件类

#### `EmailTools`
- **导入**：`from agno.tools.email import EmailTools`
- **方法**：`email_user`
- **依赖**：SMTP 配置

#### `AWSSESTool`
- **导入**：`from agno.tools.aws_ses import AWSSESTool`
- **方法**：`send_email`
- **依赖**：AWS 凭证

#### `ResendTools`
- **导入**：`from agno.tools.resend import ResendTools`
- **方法**：`send_email`
- **依赖**：需要 `RESEND_API_KEY`

#### `GmailTools`
- **导入**：`from agno.tools.gmail import GmailTools`
- **依赖**：Google OAuth 凭证

---

### 📅 日程/任务类

#### `CalComTools`
- **导入**：`from agno.tools.calcom import CalComTools`
- **说明**：Cal.com 日程预约管理
- **方法**：`get_available_slots`, `create_booking`, `get_upcoming_bookings`, `reschedule_booking`, `cancel_booking`

#### `GoogleCalendarTools`
- **导入**：`from agno.tools.googlecalendar import GoogleCalendarTools`
- **依赖**：Google OAuth 凭证

#### `TodoistTools`
- **导入**：`from agno.tools.todoist import TodoistTools`
- **方法**：`create_task`, `get_task`, `update_task`, `close_task`, `delete_task`, `get_active_tasks`, `get_projects`
- **依赖**：需要 `TODOIST_API_TOKEN`

#### `ClickUpTools`
- **导入**：`from agno.tools.clickup import ClickUpTools`
- **方法**：`list_tasks`, `create_task`, `get_task`, `update_task`, `delete_task`, `list_spaces`, `list_lists`

#### `SchedulerTools`
- **导入**：`from agno.tools.scheduler import SchedulerTools`
- **说明**：让 agent 自主创建和管理定时任务（AgentOS 内部调度）
- **方法**：`create_schedule`, `list_schedules`, `get_schedule`, `delete_schedule`, `enable_schedule`, `disable_schedule`, `get_schedule_runs`

---

### 🔧 开发协作类

#### `GithubTools`
- **导入**：`from agno.tools.github import GithubTools`
- **方法**：`search_repositories`, `list_repositories`, `create_repository`, `get_repository`, `get_pull_request`, `get_pull_request_count`, `get_repository_languages`
- **依赖**：需要 `GITHUB_TOKEN`

#### `GitlabTools`
- **导入**：`from agno.tools.gitlab import GitlabTools`
- **方法**：`list_projects`, `get_project`, `list_merge_requests`, `get_merge_request`, `list_issues`

#### `BitbucketTools`
- **导入**：`from agno.tools.bitbucket import BitbucketTools`
- **方法**：`list_repositories`, `get_repository_details`, `create_repository`, `list_repository_commits`, `list_all_pull_requests`, `get_pull_request_details`, `get_pull_request_changes`, `list_issues`

#### `JiraTools`
- **导入**：`from agno.tools.jira import JiraTools`
- **方法**：`get_issue`, `create_issue`, `search_issues`, `add_comment`, `add_worklog`

#### `LinearTools`
- **导入**：`from agno.tools.linear import LinearTools`
- **方法**：`get_user_details`, `get_teams_details`, `get_issue_details`, `create_issue`, `update_issue`, `get_user_assigned_issues`, `get_high_priority_issues`

#### `ConfluenceTools`
- **导入**：`from agno.tools.confluence import ConfluenceTools`
- **方法**：`get_page_content`, `get_all_space_detail`, `get_all_page_from_space`, `create_page`, `update_page`

#### `TrelloTools`
- **导入**：`from agno.tools.trello import TrelloTools`
- **方法**：`create_card`, `get_board_lists`, `move_card`, `get_cards`, `create_board`, `create_list`, `list_boards`

#### `NotionTools`
- **导入**：`from agno.tools.notion import NotionTools`
- **方法**：`create_page`, `update_page`, `search_pages`
- **依赖**：需要 `NOTION_TOKEN`

---

### ☁️ 云服务类

#### `AWSLambdaTools`
- **导入**：`from agno.tools.aws_lambda import AWSLambdaTools`
- **方法**：`list_functions`, `invoke_function`
- **依赖**：AWS 凭证

#### `DockerTools`
- **导入**：`from agno.tools.docker import DockerTools`
- **方法**：`list_containers`, `start_container`, `stop_container`, `remove_container`, `get_container_logs`, `inspect_container`, `run_container`, `exec_in_container`
- **依赖**：`docker` Python SDK

#### `ZoomTools`
- **导入**：`from agno.tools.zoom import ZoomTools`
- **方法**：`schedule_meeting`, `get_upcoming_meetings`, `list_meetings`, `get_meeting_recordings`, `delete_meeting`, `get_meeting`

#### `SalesforceTools`
- **导入**：`from agno.tools.salesforce import SalesforceTools`
- **方法**：`list_objects`, `describe_object`, `get_record`, `create_record`, `update_record`, `delete_record`, `query`, `search`

#### `ShopifyTools`
- **导入**：`from agno.tools.shopify import ShopifyTools`
- **说明**：Shopify 销售数据分析
- **方法**：`get_shop_info`, `get_products`, `get_orders`, `get_top_selling_products`, `get_sales_by_date_range`, `get_order_analytics`

---

### 🌍 其他服务类

#### `HackerNewsTools`
- **导入**：`from agno.tools.hackernews import HackerNewsTools`
- **说明**：免费，无需 API Key
- **方法**：`get_top_hackernews_stories`, `get_user_details`

#### `RedditTools`
- **导入**：`from agno.tools.reddit import RedditTools`
- **方法**：`get_user_info`, `get_top_posts`, `get_subreddit_info`, `get_trending_subreddits`, `create_post`, `reply_to_post`

#### `WikipediaTools`
- **导入**：`from agno.tools.wikipedia import WikipediaTools`
- **说明**：免费，无需 API Key
- **方法**：`search_wikipedia`, `search_wikipedia_and_update_knowledge_base`

#### `ArxivTools`
- **导入**：`from agno.tools.arxiv import ArxivTools`
- **说明**：免费，无需 API Key
- **方法**：`search_arxiv_and_return_articles`, `read_arxiv_papers`

#### `PubmedTools`
- **导入**：`from agno.tools.pubmed import PubmedTools`
- **说明**：PubMed 生物医学文献搜索，免费
- **方法**：`search_pubmed`

#### `SpotifyTools`
- **导入**：`from agno.tools.spotify import SpotifyTools`
- **方法**：`get_current_user`, `get_my_top_tracks`, `get_my_top_artists`, `search_playlists`, `search_artists`, `search_albums`, `get_album_tracks`

#### `XTools`
- **导入**：`from agno.tools.x import XTools`
- **说明**：X（Twitter）API 操作
- **方法**：`create_post`, `reply_to_post`, `send_dm`, `get_my_info`, `get_user_info`, `get_home_timeline`, `search_posts`

#### `GoogleMapsTools`
- **导入**：`from agno.tools.google_maps import GoogleMapsTools`
- **依赖**：需要 `GOOGLE_MAPS_API_KEY`

#### `GoogleSheetsTools`
- **导入**：`from agno.tools.googlesheets import GoogleSheetsTools`
- **依赖**：Google OAuth 凭证

#### `GoogleBigQueryTools`
- **导入**：`from agno.tools.google_bigquery import GoogleBigQueryTools`
- **依赖**：Google Cloud 凭证

#### `OpenWeatherTools`
- **导入**：`from agno.tools.openweather import OpenWeatherTools`
- **方法**：`geocode_location`, `get_current_weather`, `get_forecast`, `get_air_pollution`
- **依赖**：需要 `OPENWEATHER_API_KEY`

#### `UnsplashTools`
- **导入**：`from agno.tools.unsplash import UnsplashTools`
- **方法**：`search_photos`, `get_photo`, `get_random_photo`, `download_photo`

#### `GiphyTools`
- **导入**：`from agno.tools.giphy import GiphyTools`
- **方法**：`search_gifs`

#### `BrandfetchTools`
- **导入**：`from agno.tools.brandfetch import BrandfetchTools`
- **方法**：`search_by_identifier`, `search_by_brand`

#### `ZendeskTools`
- **导入**：`from agno.tools.zendesk import ZendeskTools`
- **方法**：`search_zendesk`

---

### 🧩 特殊/通用工具

#### `CalculatorTools`
- **导入**：`from agno.tools.calculator import CalculatorTools`
- **说明**：基础数学运算，无依赖
- **方法**：`add`, `subtract`, `multiply`, `divide`, `exponentiate`, `factorial`, `is_prime`, `square_root`

#### `SleepTools`
- **导入**：`from agno.tools.sleep import SleepTools`
- **说明**：让 agent 等待一段时间
- **方法**：`sleep`

#### `ApifyTools`
- **导入**：`from agno.tools.apify import ApifyTools`
- **说明**：Apify Actor 调用（爬虫自动化平台）
- **方法**：`register_actor`, `actor_function`

#### `CustomApiTools`
- **导入**：`from agno.tools.api import CustomApiTools`
- **说明**：通用 HTTP 请求工具
- **方法**：`make_request`

#### `Mem0Tools`
- **导入**：`from agno.tools.mem0 import Mem0Tools`
- **说明**：Mem0 外部记忆服务（第三方）
- **方法**：`add_memory`, `search_memory`, `get_all_memories`, `delete_all_memories`

#### `ZepTools` / `ZepAsyncTools`
- **导入**：`from agno.tools.zep import ZepTools, ZepAsyncTools`
- **说明**：Zep 长期记忆服务；`ZepAsyncTools` 是异步版本
- **方法**：`initialize`, `add_zep_message`, `get_zep_memory`, `search_zep_memory`

#### `EvmTools`
- **导入**：`from agno.tools.evm import EvmTools`
- **说明**：以太坊 EVM 链上交易
- **方法**：`get_max_priority_fee_per_gas`, `get_max_fee_per_gas`, `send_transaction`

#### `DoclingTools`
- **导入**：`from agno.tools.docling import DoclingTools`
- **说明**：文档格式转换（PDF/Word/PPT → Markdown/HTML/JSON 等）
- **方法**：`convert_to_markdown`, `convert_to_text`, `convert_to_html`, `convert_to_json`, `convert_to_yaml`
- **依赖**：`docling`

#### `AirflowTools`
- **导入**：`from agno.tools.airflow import AirflowTools`
- **说明**：Airflow DAG 文件读写
- **方法**：`save_dag_file`, `read_dag_file`

#### `OpenCVTools`
- **导入**：`from agno.tools.opencv import OpenCVTools`
- **说明**：摄像头图像/视频采集
- **方法**：`capture_image`, `capture_video`
- **依赖**：`opencv-python`

---

## 免费/无需 API Key 的工具（推荐优先使用）

| Tool | 说明 |
|------|------|
| `DuckDuckGoTools` | 网页搜索 |
| `WikipediaTools` | 百科检索 |
| `ArxivTools` | 学术论文搜索 |
| `PubmedTools` | 生物医学文献 |
| `HackerNewsTools` | HN 热门资讯 |
| `YFinanceTools` | 股票财务数据 |
| `CalculatorTools` | 数学计算 |
| `FileTools` | 本地文件读写 |
| `ShellTools` | Shell 命令执行 |
| `PythonTools` | Python 代码执行 |
| `DuckDbTools` | 本地 SQL 分析 |

---

## 🔌 MCP 工具（`agno/tools/mcp/`）

> **内置支持**，需额外安装 `pip install mcp`

#### `MCPTools`
- **导入**：`from agno.tools.mcp import MCPTools`
- **说明**：接入任意 MCP Server，支持 stdio / SSE / Streamable HTTP 三种连接方式
- **支持传参**：
  - `command`：stdio 模式，启动 Server 的命令字符串（如 `"uvx mcp-server-git"`）
  - `url`：HTTP 模式的 Server URL
  - `transport`：`"stdio"` / `"sse"` / `"streamable-http"`
  - `include_tools` / `exclude_tools`：过滤暴露的工具列表
  - `tool_name_prefix`：给所有工具名加前缀，避免命名冲突
  - `env`：传给 Server 进程的环境变量
  - `timeout_seconds`：连接超时（默认 10s）
- **用法**：
```python
from agno.tools.mcp import MCPTools

# stdio 模式（本地命令）
async with MCPTools(command="npx -y @modelcontextprotocol/server-filesystem /tmp") as mcp:
    agent = Agent(tools=[mcp])

# HTTP 模式
async with MCPTools(url="http://localhost:8080/mcp") as mcp:
    agent = Agent(tools=[mcp])
```

#### `MultiMCPTools`
- **导入**：`from agno.tools.mcp import MultiMCPTools`
- **说明**：同时接入多个 MCP Server
```python
from agno.tools.mcp import MultiMCPTools

async with MultiMCPTools(commands=[
    "uvx mcp-server-git --repository /repo",
    "npx -y @modelcontextprotocol/server-filesystem /data",
]) as mcp:
    agent = Agent(tools=[mcp])
```

---

## 🤖 AI 模型专用工具（`agno/tools/models/`）

> 各大模型平台的专属能力

#### `AzureOpenAITools`
- **导入**：`from agno.tools.models.azure_openai import AzureOpenAITools`
- **说明**：Azure OpenAI 服务（DALL-E 图片生成）
- **方法**：`generate_image`
- **依赖**：需要 Azure OpenAI 配置

#### `GeminiTools`
- **导入**：`from agno.tools.models.gemini import GeminiTools`
- **说明**：Google Gemini API（图片生成、视频生成）
- **方法**：`generate_image`, `generate_video`
- **依赖**：需要 `GOOGLE_API_KEY`

#### `GroqTools`
- **导入**：`from agno.tools.models.groq import GroqTools`
- **说明**：Groq 平台能力（音频转写、翻译、TTS）
- **方法**：`transcribe_audio`, `translate_audio`, `generate_speech`
- **依赖**：需要 `GROQ_API_KEY`

#### `MorphTools`
- **导入**：`from agno.tools.models.morph import MorphTools`
- **说明**：Morph Fast Apply API，专为代码编辑优化
- **方法**：`edit_file`

#### `NebiusTools`
- **导入**：`from agno.tools.models.nebius import NebiusTools`
- **说明**：Nebius Token Factory 文字生成图片
- **方法**：`generate_image`

---

## 🔵 Google 套件（`agno/tools/google/`）

> 以下工具均需 Google OAuth / Service Account 凭证，导入路径均在 `agno.tools.google.*`

#### `GmailTools`
- **导入**：`from agno.tools.google.gmail import GmailTools`
- **方法**：`get_latest_emails`, `get_emails_from_user`, `get_unread_emails`, `get_emails_by_thread`, `get_starred_emails`, `get_emails_by_context`

#### `GoogleCalendarTools`
- **导入**：`from agno.tools.google.calendar import GoogleCalendarTools`
- **方法**：`list_events`, `create_event`, `update_event`, `delete_event`, `fetch_all_events`, `find_available_slots`

#### `GoogleDriveTools`
- **导入**：`from agno.tools.google.drive import GoogleDriveTools`
- **方法**：`list_files`, `search_files`, `read_file`, `upload_file`, `download_file`

#### `GoogleSheetsTools`
- **导入**：`from agno.tools.google.sheets import GoogleSheetsTools`
- **方法**：`read_sheet`, `create_sheet`, `update_sheet`, `create_duplicate_sheet`

#### `GoogleSlidesTools`
- **导入**：`from agno.tools.google.slides import GoogleSlidesTools`
- **方法**：`create_presentation`, `get_presentation`, `list_presentations`, `add_slide`, `delete_slide`

#### `GoogleMapTools`
- **导入**：`from agno.tools.google.maps import GoogleMapTools`
- **方法**：`search_places`, `get_directions`, `validate_address`, `geocode_address`, `reverse_geocode`, `get_distance_matrix`
- **依赖**：需要 `GOOGLE_MAPS_API_KEY`

#### `GoogleBigQueryTools`
- **导入**：`from agno.tools.google.bigquery import GoogleBigQueryTools`
- **方法**：`list_tables`, `describe_table`, `run_sql_query`

> ⚠️ 注意：
> - `GoogleAuth` 是 Google 套件内部认证基类，所有 Google 工具都继承它，**不需要直接使用**
> - 旧版顶层路径（`agno.tools.googlecalendar`、`agno.tools.google_maps` 等）是历史兼容路径，新代码应优先用 `agno.tools.google.*` 子包路径

---

_统计：源码共 **125 个 Tool 类**，其中 `GoogleAuth`（认证基类）、`ZepAsyncTools`（空骨架）不直接使用，实际可用工具 **123 个**_
_覆盖搜索、爬取、数据库、AI 生成、通讯、金融、云服务、MCP、Google 套件等全部场景_
_v3：全目录递归扫描验证，与文档逐一比对，确认无遗漏_
