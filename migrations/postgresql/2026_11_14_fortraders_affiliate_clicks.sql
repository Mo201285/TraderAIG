-- Daily aggregates count requests served by TraderAIG's fixed ForTraders
-- redirect. No IP address, user-agent, cookie, referrer, signup, or purchase
-- data is collected.
CREATE TABLE IF NOT EXISTS fortraders_affiliate_click_daily (
    provider_id VARCHAR(32) NOT NULL,
    click_date VARCHAR(10) NOT NULL,
    redirect_requests INTEGER NOT NULL DEFAULT 0,
    last_redirect_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    CONSTRAINT pk_fortraders_affiliate_click_daily
        PRIMARY KEY (provider_id, click_date)
);
