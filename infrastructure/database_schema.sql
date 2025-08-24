-- WhatsApp Document Processing Bot Database Schema
-- PostgreSQL Database Schema

-- Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Users table
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    phone_number VARCHAR(20) UNIQUE NOT NULL,
    whatsapp_id VARCHAR(50) UNIQUE,
    first_name VARCHAR(100),
    last_name VARCHAR(100),
    plan_type VARCHAR(20) DEFAULT 'free' CHECK (plan_type IN ('free', 'pro', 'business')),
    monthly_receipt_limit INTEGER DEFAULT 5,
    receipts_used_this_month INTEGER DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    last_active_at TIMESTAMP WITH TIME ZONE,
    is_active BOOLEAN DEFAULT true
);

-- Categories table
CREATE TABLE categories (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(100) UNIQUE NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    emoji VARCHAR(10),
    sort_order INTEGER,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Receipts table
CREATE TABLE receipts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    receipt_number VARCHAR(100), -- Serial/Invoice/Bill number (unique identifier)
    merchant_name VARCHAR(255),
    receipt_date DATE,
    subtotal DECIMAL(10, 2),
    tax_amount DECIMAL(10, 2),
    tip_amount DECIMAL(10, 2),
    miscellaneous_amount DECIMAL(10, 2),
    total_amount DECIMAL(10, 2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'USD',
    category_id UUID REFERENCES categories(id),
    custom_category VARCHAR(100), -- For "Other" category option
    notes TEXT,
    image_url TEXT, -- S3 URL for compressed image
    original_image_url TEXT, -- S3 URL for original image
    ocr_confidence DECIMAL(3, 2), -- 0.00 to 1.00
    processing_time_ms INTEGER,
    is_duplicate BOOLEAN DEFAULT false,
    duplicate_of_id UUID REFERENCES receipts(id),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- User sessions table for conversation state management
CREATE TABLE user_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_state VARCHAR(50) NOT NULL,
    current_receipt_id UUID REFERENCES receipts(id),
    temp_data JSONB, -- Store temporary data during conversation flow
    expires_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Processing history table for audit trail
CREATE TABLE processing_history (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    receipt_id UUID REFERENCES receipts(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action VARCHAR(50) NOT NULL, -- 'upload', 'ocr_success', 'ocr_fail', 'save', 'update', 'delete'
    details JSONB,
    error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Excel reports table
CREATE TABLE excel_reports (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    report_name VARCHAR(255) NOT NULL,
    date_from DATE NOT NULL,
    date_to DATE NOT NULL,
    file_url TEXT NOT NULL, -- S3 presigned URL
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    receipt_count INTEGER NOT NULL,
    total_amount DECIMAL(10, 2) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for performance
CREATE INDEX idx_receipts_user_id ON receipts(user_id);
CREATE INDEX idx_receipts_receipt_date ON receipts(receipt_date);
CREATE INDEX idx_receipts_receipt_number ON receipts(receipt_number);
CREATE INDEX idx_receipts_created_at ON receipts(created_at);
CREATE INDEX idx_user_sessions_user_id ON user_sessions(user_id);
CREATE INDEX idx_user_sessions_expires_at ON user_sessions(expires_at);
CREATE INDEX idx_processing_history_user_id ON processing_history(user_id);
CREATE INDEX idx_processing_history_receipt_id ON processing_history(receipt_id);

-- Unique constraint for duplicate detection
CREATE UNIQUE INDEX idx_unique_receipt_per_user ON receipts(user_id, receipt_number) 
WHERE receipt_number IS NOT NULL AND is_duplicate = false;

-- Insert default categories
INSERT INTO categories (name, display_name, emoji, sort_order) VALUES
('business_meal', 'Business Meal', '🍽️', 1),
('personal_dining', 'Personal Dining', '🍕', 2),
('client_entertainment', 'Client Entertainment', '🎭', 3),
('travel_expense', 'Travel Expense', '✈️', 4),
('business_travel', 'Business Travel', '🚗', 5),
('personal_vehicle', 'Personal Vehicle', '🚙', 6),
('company_vehicle', 'Company Vehicle', '🚛', 7),
('office_supplies', 'Office Supplies', '📎', 8),
('other', 'Other', '📋', 99);

-- Function to update updated_at timestamp
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Triggers for updated_at
CREATE TRIGGER update_users_updated_at BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_receipts_updated_at BEFORE UPDATE ON receipts
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_user_sessions_updated_at BEFORE UPDATE ON user_sessions
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- Function to reset monthly receipt count
CREATE OR REPLACE FUNCTION reset_monthly_receipt_count()
RETURNS void AS $$
BEGIN
    UPDATE users SET receipts_used_this_month = 0;
END;
$$ LANGUAGE plpgsql;

-- Note: Set up a cron job to run reset_monthly_receipt_count() on the 1st of each month
