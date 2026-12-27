"""Editable supplemental footer directory; existing core links remain fixed."""
import sqlalchemy as sa
from alembic import op

revision = "20261227_portal_62_footer"
down_revision = "20261227_portal_61_identity"
branch_labels = None
depends_on = None


def upgrade():
    table=op.create_table(
        "portal_footer_links",sa.Column("id",sa.Integer,primary_key=True,autoincrement=True),
        sa.Column("section",sa.String(24),nullable=False),sa.Column("label",sa.String(64),nullable=False),
        sa.Column("href",sa.String(350),nullable=False),sa.Column("position",sa.Integer,nullable=False),
        sa.Column("visible",sa.Boolean,nullable=False),
    )
    # Frozen migration seed, not imported from mutable application code.
    items=[
        ("contact","Обсудить проект","/studio#contact",10,True),("contact","Телефон","",20,False),
        ("contact","Электронная почта","",30,False),("social","Facebook","",10,False),
        ("social","Instagram","",20,False),("social","Telegram","",30,False),("social","YouTube","",40,False),
        ("social","GitHub","https://github.com/BondarevEugene",50,True),
        ("information","Облачные интеграции","/cloud-integrations",10,True),
        ("information","Процесс работы","/trust/process",20,True),
        ("information","Numerology","https://numerologyportal-production.up.railway.app/",30,True),
        ("account","Личный кабинет","/account",10,True),("account","Войти","/account/login",20,True),
        ("account","Регистрация","/account/register",30,True),("account","Безопасность и данные","/account/security",40,True),
        ("support","Обращения в поддержку","/account/tickets",10,True),
        ("support","Восстановление пароля","/account/security/recover",20,True),
        ("legal","Политика конфиденциальности","",10,False),("legal","Условия использования","",20,False),
        ("legal","Оплата и возврат","",30,False),
    ]
    op.bulk_insert(table,[{"section":section,"label":label,"href":href,"position":position,"visible":visible}
                          for section,label,href,position,visible in items])


def downgrade():
    op.drop_table("portal_footer_links")
