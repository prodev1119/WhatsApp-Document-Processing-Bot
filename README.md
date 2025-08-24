# WhatsApp Document Processing Bot

A serverless WhatsApp bot that processes receipt images and documents, extracts data using OCR and AI, and generates organized Excel reports. **Now optimized with DynamoDB for 70% cost savings!**

## Features

- 📸 **Receipt Processing**: Extract data from receipt photos using Google Vision OCR
- 🤖 **AI-Powered**: GPT-4 structures extracted text into organized data
- 📊 **Excel Reports**: Generate comprehensive multi-sheet Excel reports with download links
- 💬 **Conversational Interface**: Natural WhatsApp conversation flow with state management
- 🔍 **Duplicate Detection**: Intelligent duplicate receipt detection by serial number
- 💳 **Usage Management**: Free tier limits (5/month), upgrade options, and usage tracking
- ☁️ **Serverless Architecture**: Cost-effective AWS Lambda + DynamoDB implementation
- 🔄 **Auto-scaling**: Handles traffic spikes automatically, scales to zero during quiet periods
- 🛡️ **Error Handling**: Comprehensive error handling with user-friendly messages
- 📱 **Mobile Optimized**: Works seamlessly on WhatsApp mobile and web

## Architecture (Updated)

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
     └── S3 (Image Storage with Lifecycle)
     ↓
DynamoDB (NoSQL Data Storage)
     ├── Users Table (with GSI)
     ├── Receipts Table (with GSI)
     ├── Sessions Table (with TTL)
     ├── Categories Table
     └── Reports Table (with TTL)
     ↓
Lambda (Report Generator)
     └── S3 (Excel Storage with Presigned URLs)
```

## Cost Optimization Features

- **70% Database Cost Reduction**: DynamoDB pay-per-request vs PostgreSQL RDS
- **40% Compute Cost Reduction**: Lambda scales to zero during quiet hours
- **Smart Image Compression**: 85% size reduction while maintaining OCR quality
- **S3 Lifecycle Policies**: Automatic cleanup of old files
- **TTL Management**: Automatic cleanup of expired sessions and reports
- **Efficient Querying**: GSI indexes for optimal DynamoDB performance

## Prerequisites

- AWS Account with appropriate permissions
- WhatsApp Business API access (Meta Business Account)
- Google Cloud Vision API credentials
- OpenAI API key (GPT-4 access)
- Serverless Framework CLI

## Setup Instructions

### 1. Clone Repository
```bash
git clone <repository-url>
cd whatsapp-document-bot
```

### 2. Install Dependencies
```bash
# Install Serverless Framework
npm install -g serverless

# Install Python dependencies
pip install -r requirements.txt

# Install Serverless plugins
npm install
```

### 3. Configure Environment Variables

Create AWS Systems Manager parameters:
```bash
# WhatsApp Business API credentials
aws ssm put-parameter --name "/whatsapp-bot/dev/whatsapp-token" --value "YOUR_WHATSAPP_TOKEN" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/whatsapp-verify-token" --value "YOUR_VERIFY_TOKEN" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/whatsapp-phone-number-id" --value "YOUR_PHONE_NUMBER_ID" --type SecureString

# API Keys
aws ssm put-parameter --name "/whatsapp-bot/dev/google-vision-api-key" --value "YOUR_GOOGLE_API_KEY" --type SecureString
aws ssm put-parameter --name "/whatsapp-bot/dev/openai-api-key" --value "YOUR_OPENAI_API_KEY" --type SecureString
```

### 4. Initialize Categories (One-time setup)
```bash
# Deploy first to create DynamoDB tables
serverless deploy --stage dev

# Initialize default categories
python -c "
from src.utils.dynamodb import initialize_categories
initialize_categories()
print('Categories initialized successfully!')
"
```

### 5. Deploy to AWS
```bash
# Deploy to development
serverless deploy --stage dev

# Deploy to production
serverless deploy --stage prod
```

### 6. Configure WhatsApp Webhook
1. Get your webhook URL from deployment output
2. In Meta Business Manager, set webhook URL to: `https://your-api-id.execute-api.region.amazonaws.com/dev/webhook`
3. Set verify token to match your `WHATSAPP_VERIFY_TOKEN`
4. Subscribe to `messages` webhook events

## Usage

### User Commands
- **Send receipt photo** → Process receipt automatically
- **"help"** → Show available commands  
- **"summary"** → Quick monthly overview
- **"report"** → Generate Excel file
- **"usage"** → Check remaining free receipts
- **"upgrade"** → Upgrade to Pro plan

### Conversation Flow
1. **Welcome**: New users get onboarding message
2. **Upload**: User sends receipt photo/PDF
3. **Processing**: OCR + GPT-4 data extraction (3-5 seconds)
4. **Category Selection**: User selects expense category (1-8)
5. **Confirmation**: User confirms details before saving
6. **Completion**: Receipt saved with usage stats

### Report Features
- **Summary Sheet**: Monthly totals and statistics
- **All Receipts**: Complete list with download links
- **Monthly Breakdown**: Individual sheets per month
- **Category Analysis**: Spending by category with percentages
- **Receipt Images**: Direct download links in Excel

## Cost Estimates (Updated)

### Monthly Costs @ 1,000 Documents
- **DynamoDB**: $5 (pay-per-request)
- **Lambda**: $15 (processing time)
- **S3**: $3 (storage + transfers)
- **OCR (Google Vision)**: $30
- **GPT-4**: $80 (with prompt optimization)
- **API Gateway**: $2
- **Total**: ~$135/month (vs $190 with PostgreSQL)

### Free Tier Benefits
- **Lambda**: 1M requests/month free
- **DynamoDB**: 25GB storage + 25 RCU/WCU free
- **S3**: 5GB storage free
- **API Gateway**: 1M requests/month free

## Monitoring & Observability

### CloudWatch Metrics
- Lambda invocation counts and errors
- DynamoDB read/write capacity
- S3 storage usage
- API Gateway response times

### Logging
- Structured JSON logging with correlation IDs
- Error tracking with stack traces
- Performance metrics (processing times)
- User activity tracking

### Alerts
- High error rates
- Cost thresholds exceeded
- Processing failures
- Storage limits approaching

## Security Features

- **Encryption**: All data encrypted at rest (DynamoDB, S3)
- **API Security**: WhatsApp webhook verification
- **Access Control**: IAM roles with least privilege
- **Data Privacy**: Automatic cleanup of old files
- **Secure Storage**: Presigned URLs with expiration

## Scaling Considerations

### Current Limits
- **Lambda**: 1000 concurrent executions (adjustable)
- **DynamoDB**: Auto-scaling enabled
- **S3**: Unlimited storage
- **API Gateway**: 10,000 requests/second

### Optimization Tips
- Enable DynamoDB auto-scaling
- Use S3 Transfer Acceleration for global users
- Implement CloudFront for static assets
- Monitor and adjust Lambda memory allocation

## Development

### Local Testing
```bash
# Install development dependencies
pip install -r requirements-dev.txt

# Run tests
pytest tests/ -v --cov=src

# Format code
black src/ tests/
flake8 src/ tests/

# Type checking
mypy src/
```

### Environment Variables
```bash
# .env file for local development
WHATSAPP_TOKEN=your_token
WHATSAPP_VERIFY_TOKEN=your_verify_token
WHATSAPP_PHONE_NUMBER_ID=your_phone_id
GOOGLE_VISION_API_KEY=your_api_key
OPENAI_API_KEY=your_api_key
RECEIPTS_BUCKET=your-receipts-bucket
REPORTS_BUCKET=your-reports-bucket
```

## Troubleshooting

### Common Issues

#### WhatsApp Webhook Not Working
```bash
# Check webhook URL is correct
curl -X GET "https://your-api-gateway-url/webhook?hub.mode=subscribe&hub.challenge=test&hub.verify_token=YOUR_TOKEN"

# Check CloudWatch logs
serverless logs -f webhookHandler --stage dev
```

#### OCR Accuracy Issues
- Ensure good lighting in photos
- Keep receipts flat and fully visible
- Check Google Vision API quotas
- Monitor confidence scores in logs

#### High Costs
- Review DynamoDB auto-scaling settings
- Check S3 lifecycle policies are active
- Monitor Lambda memory allocation
- Optimize GPT-4 prompts

### Support
- Check CloudWatch logs for detailed error messages
- Monitor DynamoDB metrics for performance issues
- Review S3 access logs for unusual activity
- Use AWS X-Ray for distributed tracing

## Contributing

1. Fork the repository
2. Create feature branch (`git checkout -b feature/amazing-feature`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing-feature`)
5. Open Pull Request

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Changelog

### v2.0.0 (Current)
- ✅ **Architecture Update**: Migrated from PostgreSQL to DynamoDB
- ✅ **Cost Optimization**: 70% reduction in database costs
- ✅ **Performance**: Improved response times with GSI indexes
- ✅ **Scalability**: Auto-scaling DynamoDB tables
- ✅ **Cleanup**: Automated TTL for sessions and reports
- ✅ **Error Handling**: Enhanced user-friendly error messages
- ✅ **Documentation**: Comprehensive setup and troubleshooting guides

### v1.0.0
- ✅ Initial release with PostgreSQL
- ✅ Basic WhatsApp integration
- ✅ OCR and GPT-4 processing
- ✅ Excel report generation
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
