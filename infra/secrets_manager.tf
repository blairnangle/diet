# Goodreads (an empty cookie selects public fallback)

resource "aws_secretsmanager_secret" "goodreads_cookie" {
  name = "diet-goodreads-cookie"
}

resource "aws_secretsmanager_secret_version" "goodreads_cookie" {
  secret_id     = aws_secretsmanager_secret.goodreads_cookie.id
  secret_string = jsonencode({ cookie = var.goodreads_cookie })
}

# Instapaper

resource "aws_secretsmanager_secret" "instapaper_oauth_consumer_id" {
  name = "diet-instapaper-oauth-consumer-id"
}

resource "aws_secretsmanager_secret_version" "instapaper_oauth_consumer_id" {
  secret_id     = aws_secretsmanager_secret.instapaper_oauth_consumer_id.id
  secret_string = var.instapaper_oauth_consumer_id
}

resource "aws_secretsmanager_secret" "instapaper_oauth_consumer_secret" {
  name = "diet-instapaper-oauth-consumer-secret"
}

resource "aws_secretsmanager_secret_version" "instapaper_oauth_consumer_secret" {
  secret_id     = aws_secretsmanager_secret.instapaper_oauth_consumer_secret.id
  secret_string = var.instapaper_oauth_consumer_secret
}

resource "aws_secretsmanager_secret" "instapaper_password" {
  name = "diet-instapaper-password"
}

resource "aws_secretsmanager_secret_version" "instapaper_password" {
  secret_id     = aws_secretsmanager_secret.instapaper_password.id
  secret_string = var.instapaper_password
}
