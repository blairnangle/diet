variable "aws_account_number" {}
variable "instapaper_oauth_consumer_id" {}
variable "instapaper_oauth_consumer_secret" {}
variable "instapaper_password" {}

variable "goodreads_cookie" {
  type      = string
  sensitive = true
  default   = ""
}
