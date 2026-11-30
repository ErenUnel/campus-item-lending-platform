def write_loan_notification(connection, recipient_id, request_id, kind, occurred_at):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO public.notification (recipient_id, request_id, kind, created_at)
            VALUES (%s, %s, %s, %s)
            """,
            (recipient_id, request_id, kind, occurred_at),
        )
