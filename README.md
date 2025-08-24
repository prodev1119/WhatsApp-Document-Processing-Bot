# WhatsApp Document Processing Bot

A serverless WhatsApp bot that processes receipt images and documents, extracts data using OCR and AI, and generates organized Excel reports.

## Features

- 📸 **Receipt Processing**: Extract data from receipt photos using Google Vision OCR
- 🤖 **AI-Powered**: GPT-4 structures extracted text into organized data
- 📊 **Excel Reports**: Generate comprehensive multi-sheet Excel reports
- 💬 **Conversational Interface**: Natural WhatsApp conversation flow
- 🔍 **Duplicate Detection**: Intelligent duplicate receipt detection
- 💳 **Usage Management**: Free tier limits and subscription handling
- ☁️ **Serverless Architecture**: Cost-effective AWS Lambda implementation

## Architecture

```
WhatsApp User
     ↓
WhatsApp Business API
     ↓
API Gateway → Lambda (Webhook Handler)
     ↓
Lambda (Document Processor)
     ├── Google Vision API (OCR)
     ├── OpenAI GPT-4 (Data Structuring)
     └── S3 (Image Storage)
     ↓
PostgreSQL RDS (Data Storage)
     ↓
Lambda (Report Generator)
     └── S3 (Excel Storage)
```

## Prerequisites

- AWS Account with appropriate permissions
- WhatsApp Business API access
- Google Cloud Vision API credentials
- OpenAI API key
- PostgreSQL database (RDS recommended)

## Setup Instructions

### 1. Clone Repository
```bash
git clone <repository-url>
cd whatsapp-document-bot
```

### 2. Install Dependencies
```bash
npm install -g serverless
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Create AWS Systems Manager parameters:
```bash
aws ssm put-parameter --name "/whatsapp-bot/dev/database-url" --value "postgresql://..." --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/whatsapp-token" --value "YOUR_TOKEN" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/whatsapp-verify-token" --value "YOUR_VERIFY_TOKEN" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/google-vision-api-key" --value "YOUR_API_KEY" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/openai-api-key" --value "YOUR_API_KEY" --type SecureString
```

### 4. Database Setup
```bash
psql -h your-rds-endpoint -U postgres -f infrastructure/database_schema.sql
```

### 5. Deploy to AWS
```bash
serverless deploy --stage dev
```

### 6. Configure WhatsApp Webhook
1. Get your API Gateway endpoint from deployment output
2. Configure webhook URL in WhatsApp Business API settings:
   - URL: `https://your-api-id.execute-api.region.amazonaws.com/dev/webhook`
   - Verify Token: Your configured verify token

## Usage

### User Commands

- **Send receipt photo**: Automatically processes and extracts data
- `help` - Show available commands
- `summary` - Get monthly expense summary
- `report` - Generate Excel report
- `usage` - Check remaining free receipts
- `upgrade` - View upgrade options

### Conversation Flow

1. User sends receipt image
2. Bot processes and extracts data
3. Bot asks for expense category
4. User selects category
5. Bot confirms and saves expense
6. User can generate reports anytime

## Cost Optimization

- **Serverless Architecture**: Pay only for actual usage
- **Image Compression**: 85% size reduction before OCR
- **Smart Caching**: Avoid duplicate processing
- **Batch Processing**: Efficient API usage
- **Auto-scaling**: Handle traffic spikes automatically

### Estimated Costs (per 1000 documents)
- OCR: $30
- GPT-4: $80
- Infrastructure: $10
- **Total: ~$120**

## Development

### Local Testing
```bash
# Test webhook handler
serverless invoke local -f webhookHandler -p tests/events/webhook_message.json

# Test document processor
serverless invoke local -f processDocument -p tests/events/process_document.json
```

### Running Tests
```bash
pytest tests/ -v --cov=src
```

### Code Formatting
```bash
black src/
flake8 src/
```

## Monitoring

- **CloudWatch Logs**: All Lambda functions log to CloudWatch
- **CloudWatch Metrics**: Monitor invocations, errors, duration
- **Cost Explorer**: Track AWS spending
- **Database Monitoring**: RDS performance insights

## Security

- All API keys stored in AWS Systems Manager Parameter Store
- S3 buckets configured with encryption at rest
- PostgreSQL connections use SSL
- WhatsApp webhook verification
- Presigned URLs expire after 7 days

## Troubleshooting

### Common Issues

1. **OCR Quality Issues**
   - Ensure images are well-lit and clear
   - Check Google Vision API quotas
   - Review OCR confidence scores in logs

2. **Lambda Timeouts**
   - Increase timeout in serverless.yml
   - Check for large image processing
   - Monitor CloudWatch logs

3. **Database Connection Issues**
   - Verify RDS security groups
   - Check connection pool settings
   - Review PostgreSQL logs

## Support

For issues or questions:
1. Check CloudWatch logs for errors
2. Review the troubleshooting guide
3. Contact support with error details

## License

This project is proprietary and confidential.
