from django.db import models
from django.utils import timezone
from django.utils.html import linebreaks
from django.utils.safestring import mark_safe
from django.utils.text import slugify
import nh3


ARTICLE_TAGS = {
    "p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em",
    "b", "i", "u", "s", "blockquote", "ul", "ol", "li", "hr", "pre",
    "code", "a", "img", "table", "thead", "tbody", "tr", "th", "td",
}
ARTICLE_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
}


def sanitize_article(content):
    """Preserve newsletter formatting while removing executable HTML and unsafe URLs."""
    if not nh3.is_html(content):
        content = linebreaks(content, autoescape=True)
    return nh3.clean(
        content,
        tags=ARTICLE_TAGS,
        attributes=ARTICLE_ATTRIBUTES,
        url_schemes={"http", "https", "mailto"},
        clean_content_tags={"script", "style", "iframe", "object", "svg", "math", "template"},
    )

class Newsletter(models.Model):
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True, blank=True)
    excerpt = models.TextField(blank=True)
    content = models.TextField()
    author = models.CharField(max_length=100, default="Editorial Team")
    published_date = models.DateField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-published_date']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        super().save(*args, **kwargs)

    @property
    def rendered_content(self):
        return mark_safe(sanitize_article(self.content))

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "slug": self.slug,
            "excerpt": self.excerpt,
            "content": sanitize_article(self.content),
            "author": self.author,
            "published_date": self.published_date.isoformat(),
        }
